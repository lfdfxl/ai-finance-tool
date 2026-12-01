"""板块数据业务逻辑。

用途: 把「同花顺行业指数 + 东财个股估值聚合」组装成板块视图需要的结构：
      板块列表（含当日涨跌）、板块详情（指数 / 平均 PE / 平均 PB /
      加权平均 PE / 加权平均 PB + 估值带），以及个股、大盘的同框叠加序列。
模块: service.sector
作者: WorkBuddy
创建/更新时间: 2026-11-29
依赖: app.datasource.sector, app.datasource.turnover, app.dto.sector

口径与取数策略:
    1. **分类口径**：展示沿用同花顺 90 个行业（``881xxx``），板块指数直接取
       同花顺行业指数日线（按年文件，落 ``daily_ohlcv``，kind=SECTOR）。
    2. **估值口径**：同花顺匿名只放出前 100 只成分股（第 6 页起强制登录），
       按代码序截断会让加权估值严重有偏，**不能用**。改为用东财全市场个股
       估值（``RPT_VALUEANALYSIS_DET``，带 ``BOARD_NAME``）按申万二级板块
       归组聚合，行业名到板块名的映射见 ``domain.sector_boards``。
       对不上板块的行业（映射不到任何板块）估值留空，**不猜、不借用邻块**。
    3. 平均 PE/PB = 截面算术平均，只取正值；
       加权 PE/PB = 整体法 ``Σ总市值 / Σ(总市值/PE)``，同样只纳入正值样本。
       与股价页一致：非正样本一律剔除，并在 meta 里给出剔除数量。
    4. **缓存**：板块指数逐日落 ``daily_ohlcv``；个股估值底座逐日整日替换，
       所有板块共用；板块聚合结果落 ``sector_valuation_daily``。
       首次回填在后台线程里推进，请求路径只读已有缓存，不为等待上游而阻塞。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.datasource.sector import SectorDataSource, SectorDataSourceError
from app.datasource.turnover import TurnoverDataProvider, TurnoverDataSourceError
from app.domain.enums import BandMethod
from app.domain.sector_boards import resolve_boards
from app.domain.valuation import compute_bands
from app.dto.sector import (
    OverlayPoint,
    OverlaySeries,
    SectorBandValues,
    SectorBands,
    SectorBrief,
    SectorCatalog,
    SectorDetail,
    SectorListMeta,
    SectorMeta,
    SectorOverlay,
    SectorPoint,
)
from app.repository.daily_ohlcv_repo import DailyOhlcvRepository
from app.repository.market_cache_repo import MarketCacheRepository
from app.repository.sector_repo import SectorRepository
from app.service.market_service import required_last_trading_day

logger = logging.getLogger(__name__)

#: 板块指数日线可用天数范围
SECTOR_MIN_DAYS = 60
SECTOR_MAX_DAYS = 1250
SECTOR_DEFAULT_DAYS = 250

#: 行业目录的检查间隔（小时）：同花顺调整行业不是每天的事，一天查一次足够
_CATALOG_TTL_HOURS = 24

#: 估值底座目标历史：与详情可选的最大区间（5 年）一致。
#: 东财全市场 5 年约 628 万行 / 629 页，一次拉完既慢又占库，
#: 所以后台每轮只推进一段（约一年），由下一次请求或同一轮循环继续。
_HISTORY_TARGET_DAYS = SECTOR_MAX_DAYS
_BACKFILL_CHUNK_DAYS = SECTOR_DEFAULT_DAYS
_BACKFILL_MAX_ROUNDS = 8

#: 后台回填的并发互斥键（两个进程/两次请求只允许一个在跑）
_BACKFILL_LOCK_KEY = "sector:valuation:backfill"
_BACKFILL_LOCK_HOURS = 0.25

#: 估值带分位（与股价/PE/PB 页面保持同一标准）
_HIGH_PERCENTILE = Decimal("0.8")
_LOW_PERCENTILE = Decimal("0.2")

_SECTOR_DISCLAIMER = (
    "板块分类沿用同花顺行业，板块指数取自同花顺行业指数；"
    "板块平均/加权 PE、PB 由成分口径的个股估值聚合计算，"
    "与行情软件展示的板块估值可能存在口径差异，仅供参考，不构成投资建议。"
)

_INDEX_SOURCE = "10jqka:sector-index"
_VALUATION_SOURCE = "eastmoney:valuation+local-aggregate"


def _f(value: Optional[Decimal], digits: int = 2) -> Optional[float]:
    """Decimal → float（图表用），保留指定小数位；None 保持 None。"""
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return float(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _direction(change_pct: Optional[Decimal]) -> str:
    if change_pct is None:
        return "flat"
    if change_pct > 0:
        return "up"
    if change_pct < 0:
        return "down"
    return "flat"


def _calendar_span(days: int) -> int:
    """交易日根数 → 需要的自然日跨度（含节假日余量）。"""
    return int(days * 1.55) + 15


def _band(values: Sequence[Optional[Decimal]]) -> SectorBandValues:
    """按分位数法算三条参考线。"""
    result = compute_bands(
        values,
        high_percentile=_HIGH_PERCENTILE,
        low_percentile=_LOW_PERCENTILE,
        # 指数点位恒为正，不做剔除；PE/PB 由调用方决定是否剔除
        drop_non_positive=False,
    )
    return SectorBandValues(
        high=_f(result.high, 4),
        avg=_f(result.avg, 4),
        low=_f(result.low, 4),
        sampleSize=result.sample_size,
        filteredOut=result.filtered_out,
    )


def _band_positive(values: Sequence[Optional[Decimal]]) -> SectorBandValues:
    """PE/PB 用：剔除非正样本后再算分位。"""
    result = compute_bands(
        values,
        high_percentile=_HIGH_PERCENTILE,
        low_percentile=_LOW_PERCENTILE,
        drop_non_positive=True,
    )
    return SectorBandValues(
        high=_f(result.high, 4),
        avg=_f(result.avg, 4),
        low=_f(result.low, 4),
        sampleSize=result.sample_size,
        filteredOut=result.filtered_out,
    )


class SectorService:
    """板块视图组装。

    Args:
        provider: 行业目录与个股估值数据源。
        turnover_provider: 板块指数日线数据源（同花顺按年取）。
        chart_service: 可选，个股叠加序列复用估值图表服务。
    """

    def __init__(
        self,
        provider: SectorDataSource,
        turnover_provider: Optional[TurnoverDataProvider] = None,
        chart_service=None,
    ) -> None:
        self.provider = provider
        self.turnover_provider = turnover_provider
        self.chart_service = chart_service
        self._backfill_thread: Optional[threading.Thread] = None
        self._backfill_guard = threading.Lock()

    # ------------------------------------------------------------------ 目录
    def catalog(self, session: Session) -> SectorCatalog:
        """返回全部行业及其实时状态。

        Args:
            session: 数据库会话。

        Raises:
            SectorDataSourceError: 首次取目录失败且本地也没有。
        """
        warnings: List[str] = []
        fetched = self._ensure_catalog(session, warnings)

        repo = SectorRepository(session)
        rows = repo.list_catalog()
        if not rows:
            raise SectorDataSourceError("行业目录为空：上游未返回且本地无缓存")

        bars = self._recent_bars(session, [r.code for r in rows], days=12)
        items: List[SectorBrief] = []
        latest_date: Optional[str] = None
        for row in rows:
            series = bars.get(row.code) or []
            close = None
            change_pct: Optional[Decimal] = None
            if series:
                close = _dec(series[-1].close)
                if len(series) >= 2:
                    prev = _dec(series[-2].close)
                    if prev is not None and prev > 0 and close is not None:
                        change_pct = (close - prev) / prev * Decimal(100)
                if latest_date is None or series[-1].trade_date > latest_date:
                    latest_date = series[-1].trade_date
            items.append(
                SectorBrief(
                    code=row.code,
                    name=row.name,
                    close=_f(close),
                    changePct=_f(change_pct),
                    direction=_direction(change_pct),
                    valuationAvailable=bool(row.valuation_sample_size),
                    sampleSize=row.valuation_sample_size or 0,
                )
            )

        base_first, base_last = repo.valuation_coverage()
        if base_last is None:
            warnings.append("板块估值底座尚未回填，平均/加权 PE、PB 需等待后台补齐后显示")
        # 有行业还没有指数日线时顺带预热：列表里的涨跌幅全靠它，空着就是满屏「—」
        if sum(1 for series in bars.values() if not series) > 3:
            self._kick_backfill()
        return SectorCatalog(
            items=items,
            meta=SectorListMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                tradeDate=latest_date,
                valuationDate=base_last,
                source=_INDEX_SOURCE,
                valuationSource=_VALUATION_SOURCE,
                fromCache=not fetched,
                warnings=warnings,
                disclaimer=_SECTOR_DISCLAIMER,
            ),
        )

    # ------------------------------------------------------------------ 详情
    def detail(
        self,
        session: Session,
        code: str,
        days: int = SECTOR_DEFAULT_DAYS,
        overlay_code: Optional[str] = None,
        market_code: str = "SH000001",
    ) -> SectorDetail:
        """组装单个板块的详情。

        Args:
            session: 数据库会话。
            code: 同花顺行业代码（881xxx）。
            days: 交易日根数，夹到 ``[60, 1250]``。
            overlay_code: 叠加个股代码（6 位数字），None 表示不叠加。
            market_code: 对照大盘指数代码，默认上证指数。

        Raises:
            SectorDataSourceError: 行业不存在，或指数日线既取不到也没有缓存。
        """
        days = max(SECTOR_MIN_DAYS, min(int(days), SECTOR_MAX_DAYS))
        warnings: List[str] = []
        fetched = self._ensure_catalog(session, warnings)

        repo = SectorRepository(session)
        row = repo.get_catalog(code)
        if row is None:
            raise SectorDataSourceError(f"行业不存在：{code}")

        today = date.today()
        start = today - timedelta(days=_calendar_span(days))

        if self._ensure_series(session, "SECTOR", code, row.name, start, warnings):
            fetched = True

        bars = self._load_recent_series(session, "SECTOR", code, start, days)
        if not bars:
            raise SectorDataSourceError(f"{row.name} 的板块指数日线不可用（上游未响应且本地无缓存）")

        end = date.fromisoformat(bars[-1].trade_date)
        bar_start = date.fromisoformat(bars[0].trade_date)

        valuation, val_fetched = self._sync_valuation(
            session,
            row,
            bar_start,
            end,
            warnings,
            expected_dates=[b.trade_date for b in bars],
        )
        fetched = fetched or val_fetched

        boards = resolve_boards(row.name, repo.board_names())
        points: List[SectorPoint] = []
        index_vals: List[Optional[Decimal]] = []
        avg_pe_vals: List[Optional[Decimal]] = []
        avg_pb_vals: List[Optional[Decimal]] = []
        w_pe_vals: List[Optional[Decimal]] = []
        w_pb_vals: List[Optional[Decimal]] = []
        for bar in bars:
            item = valuation.get(bar.trade_date)
            close = _dec(bar.close)
            avg_pe = _dec(item.avg_pe) if item else None
            avg_pb = _dec(item.avg_pb) if item else None
            w_pe = _dec(item.weighted_pe) if item else None
            w_pb = _dec(item.weighted_pb) if item else None
            index_vals.append(close)
            avg_pe_vals.append(avg_pe)
            avg_pb_vals.append(avg_pb)
            w_pe_vals.append(w_pe)
            w_pb_vals.append(w_pb)
            points.append(
                SectorPoint(
                    date=bar.trade_date,
                    close=_f(close),
                    avgPe=_f(avg_pe),
                    avgPb=_f(avg_pb),
                    weightedPe=_f(w_pe),
                    weightedPb=_f(w_pb),
                )
            )

        bands = SectorBands(
            index=_band(index_vals),
            avgPe=_band_positive(avg_pe_vals),
            avgPb=_band_positive(avg_pb_vals),
            weightedPe=_band_positive(w_pe_vals),
            weightedPb=_band_positive(w_pb_vals),
        )

        # 叠加序列的区间必须与板块图对齐：用日线首日而不是日历起点，
        # 否则大盘/个股会多出前面那段板块没有数据的时间，横轴被白白拉长
        overlay = self._overlays(session, bar_start, end, overlay_code, market_code, warnings)

        sample = 0
        for item in valuation.values():
            sample = max(sample, item.sample_size or 0)

        return SectorDetail(
            code=row.code,
            name=row.name,
            points=points,
            bands=bands,
            overlay=overlay,
            meta=SectorMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                tradeDate=bars[-1].trade_date,
                start=bars[0].trade_date,
                end=bars[-1].trade_date,
                days=days,
                source=_INDEX_SOURCE,
                valuationSource=_VALUATION_SOURCE,
                boardNames=list(boards),
                sampleSize=sample,
                bandMethod=BandMethod.QUANTILE,
                highPercentile=str(_HIGH_PERCENTILE),
                lowPercentile=str(_LOW_PERCENTILE),
                fromCache=not fetched,
                warnings=warnings,
                disclaimer=_SECTOR_DISCLAIMER,
            ),
        )

    # -------------------------------------------------------------- 目录缓存
    def _ensure_catalog(self, session: Session, warnings: List[str]) -> bool:
        """确保行业目录存在且当天校验过，返回本次是否回源。"""
        repo = SectorRepository(session)
        cache = MarketCacheRepository(session)
        rows = repo.list_catalog()
        if rows and cache.get("sector:catalog:checked", _CATALOG_TTL_HOURS) is not None:
            return False
        try:
            items = self.provider.fetch_catalog()
        except SectorDataSourceError as exc:
            logger.warning("行业目录不可用：%s", exc)
            if rows:
                warnings.append("行业目录本次未能校验，展示的是本地已有分类")
                return False
            raise
        boards = repo.board_names()
        payload = []
        for item in items:
            targets = resolve_boards(item.name, boards) if boards else ()
            payload.append((item.code, item.name, ",".join(targets)))
        repo.upsert_catalog(payload)
        cache.put("sector:catalog:checked", {"count": len(payload)})
        return True

    # -------------------------------------------------------------- 指数日线
    def _ensure_series(
        self,
        session: Session,
        kind: str,
        code: str,
        name: str,
        start: date,
        warnings: List[str],
    ) -> bool:
        """确保 ``daily_ohlcv`` 覆盖到最近交易日，返回本次是否回源。

        按年补齐：同花顺按年分文件，一年一次请求天然幂等；只补缺失的年份，
        一个月内重复打开页面不会再多发请求。
        """
        if self.turnover_provider is None:
            return False
        repo = DailyOhlcvRepository(session)
        first, last = repo.coverage(kind, code)
        today = date.today()
        required = required_last_trading_day(today, datetime.now())

        need: set[int] = set()
        if first is None:
            need.update(range(start.year, today.year + 1))
        else:
            if first.year > start.year:
                need.update(range(start.year, first.year + 1))
            if last is None or last < required:
                need.update(range((last or start).year, today.year + 1))
        if not need:
            return False
        try:
            rows = self.turnover_provider.fetch_years(kind, code, sorted(need))
        except TurnoverDataSourceError as exc:
            logger.warning("板块指数补数失败 code=%s err=%s", code, exc)
            if first is None:
                raise SectorDataSourceError(f"{name} 板块指数暂不可用：{exc}") from exc
            warnings.append(f"{name} 板块指数本次未能增量更新，展示的是本地已有数据")
            return False
        repo.upsert_many(kind, code, rows, _INDEX_SOURCE)
        return True

    def _load_recent_series(
        self, session: Session, kind: str, code: str, start: date, days: int
    ) -> List:
        """读区间日线并保留最后 ``days`` 根。"""
        repo = DailyOhlcvRepository(session)
        rows = repo.load_range(kind, code, start, date.today())
        if len(rows) > days:
            rows = rows[-days:]
        return rows

    def _recent_bars(
        self, session: Session, codes: Sequence[str], days: int = 12
    ) -> Dict[str, List]:
        """批量读多个板块的近期日线（列表页算涨跌幅用）。"""
        repo = DailyOhlcvRepository(session)
        start = date.today() - timedelta(days=days * 2 + 10)
        grouped: Dict[str, List] = {}
        for code in codes:
            rows = repo.load_range("SECTOR", code, start, date.today())
            grouped[code] = rows[-2:] if len(rows) > 2 else rows
        return grouped

    # -------------------------------------------------------------- 估值聚合
    def _sync_valuation(
        self,
        session: Session,
        row,
        start: date,
        end: date,
        warnings: List[str],
        boards_all: Optional[Sequence[str]] = None,
        expected_dates: Optional[Sequence[str]] = None,
    ) -> Tuple[Dict[str, object], bool]:
        """把区间内的板块估值聚合结果准备到 ``sector_valuation_daily``。

        Args:
            session: 数据库会话。
            row: ``sector_catalog`` 行。
            start: 区间起始（含）。
            end: 区间结束（含）。
            warnings: 收集降级提示。
            boards_all: 已解析好的全市场板块名集合（批量场景传一次，避免反复扫表）。
            expected_dates: 该板块的交易日清单（来自板块指数日线）。
                给了就按「逐日对齐」判断是否缺算——底座补数会让按日聚合失效，
                用比值容差会漏判成"已覆盖"。

        Returns:
            ``({trade_date: SectorValuationDailyRow}, 是否回源过)``
        """
        repo = SectorRepository(session)
        existing = {r.trade_date: r for r in repo.load_valuation_range(row.code, start, end)}
        boards = resolve_boards(row.name, boards_all or repo.board_names())

        base_first, base_last = repo.valuation_coverage()
        if base_last is None:
            warnings.append("板块估值底座尚未回填，正在后台补齐，稍后刷新即可看到平均/加权 PE、PB")
            self._kick_backfill()
            return existing, False

        if base_first is not None and start < date.fromisoformat(base_first):
            # 底座初期只回填最近一年：选 3/5 年时不能把截断后的曲线当成全部历史。
            warnings.append(
                f"本地估值历史最早为 {base_first}，更早区间正在后台回填，刷新后可看完整曲线"
            )
            self._kick_backfill()

        # 底座与请求区间的交集才是能算的部分
        eff_start = max(start, date.fromisoformat(base_first)) if base_first else start
        eff_end = min(end, date.fromisoformat(base_last))
        if eff_start > eff_end:
            warnings.append(
                "本地估值数据未覆盖该区间，已安排后台回填；当前只展示板块指数"
            )
            self._kick_backfill()
            return existing, False
        if not boards:
            warnings.append(
                f"「{row.name}」没有可对齐的成分板块，平均/加权 PE、PB 暂不提供"
            )
            return existing, False

        covered = [
            d
            for d in existing
            if eff_start.isoformat() <= d <= eff_end.isoformat()
        ]
        if expected_dates:
            missing = [
                d
                for d in expected_dates
                if eff_start.isoformat() <= d <= eff_end.isoformat() and d not in existing
            ]
            if not missing:
                return existing, False
        else:
            need_days = _count_weekdays(eff_start, eff_end)
            if len(covered) >= need_days * 0.9:
                return existing, False

        aggregates = self._aggregate(repo, boards, eff_start, eff_end)
        if not aggregates:
            warnings.append("区间内没有可用的成分股估值样本，估值序列留空")
            return existing, False

        repo.clear_valuation_range(row.code, eff_start, eff_end)
        repo.upsert_valuation(row.code, aggregates, _VALUATION_SOURCE)
        sample = max((int(a["sample_size"]) for a in aggregates), default=0)
        repo.mark_valuation(row.code, eff_start, eff_end, sample)
        session.commit()

        merged = {r.trade_date: r for r in repo.load_valuation_range(row.code, start, end)}
        return merged, True

    def _aggregate(
        self, repo: SectorRepository, boards: Sequence[str], start: date, end: date
    ) -> List[Dict[str, object]]:
        """按交易日聚合成分股估值（全程 Decimal，不过 float）。"""
        rows = repo.load_points(boards, start, end)
        if not rows:
            return []

        by_date: Dict[str, List] = {}
        for item in rows:
            by_date.setdefault(item.trade_date, []).append(item)

        out: List[Dict[str, object]] = []
        for trade_date in sorted(by_date):
            group = by_date[trade_date]
            # 亏损股与无市值样本不参与任何口径：PE<=0 时 Σ(市值/PE) 是负数，
            # 会把整体法算出负 PE，这类样本必须整体剔除而不是只从分子剔。
            pe_rows = [
                p
                for p in group
                if p.pe_ttm is not None
                and p.pe_ttm > 0
                and p.total_mv is not None
                and p.total_mv > 0
            ]
            pb_rows = [
                p
                for p in group
                if p.pb_mrq is not None
                and p.pb_mrq > 0
                and p.total_mv is not None
                and p.total_mv > 0
            ]
            avg_pe = (
                sum(p.pe_ttm for p in pe_rows) / Decimal(len(pe_rows)) if pe_rows else None
            )
            avg_pb = (
                sum(p.pb_mrq for p in pb_rows) / Decimal(len(pb_rows)) if pb_rows else None
            )

            # 整体法：Σ市值 / Σ(市值/PE)，分母即 Σ净利润
            w_pe = None
            if pe_rows:
                cap = sum(p.total_mv for p in pe_rows)
                earnings = sum(p.total_mv / p.pe_ttm for p in pe_rows)
                if earnings > 0:
                    w_pe = cap / earnings
            w_pb = None
            if pb_rows:
                cap = sum(p.total_mv for p in pb_rows)
                book = sum(p.total_mv / p.pb_mrq for p in pb_rows)
                if book > 0:
                    w_pb = cap / book

            out.append(
                {
                    "trade_date": trade_date,
                    "avg_pe": avg_pe,
                    "avg_pb": avg_pb,
                    "weighted_pe": w_pe,
                    "weighted_pb": w_pb,
                    "sample_size": len(group),
                }
            )
        return out

    # -------------------------------------------------------------- 叠加序列
    def _overlays(
        self,
        session: Session,
        start: date,
        end: date,
        overlay_code: Optional[str],
        market_code: str,
        warnings: List[str],
    ) -> SectorOverlay:
        """组装个股与大盘的对照序列（前端按首日归一化后同框）。"""
        overlay = SectorOverlay()

        self._ensure_series(session, "INDEX", market_code, "大盘指数", start, warnings)
        market_rows = DailyOhlcvRepository(session).load_range(
            "INDEX", market_code, start, end
        )
        if market_rows:
            overlay.market = OverlaySeries(
                code=market_code,
                name=_MARKET_NAMES.get(market_code, market_code),
                kind="market",
                points=[
                    OverlayPoint(date=r.trade_date, close=_f(_dec(r.close))) for r in market_rows
                ],
            )

        if overlay_code and self.chart_service is not None:
            series = self._stock_series(session, overlay_code, start, end, warnings)
            if series is not None:
                overlay.stock = series
        return overlay

    def _stock_series(
        self, session: Session, code: str, start: date, end: date, warnings: List[str]
    ) -> Optional[OverlaySeries]:
        """取个股的价格/PE/PB 序列（复用估值图表服务，自带缓存与降级）。"""
        from app.domain.enums import Adjust, Market, Metric
        from app.dto.chart import ValuationChartQuery

        try:
            data = self.chart_service.get_chart(
                session,
                Market.A_SHARE,
                code,
                ValuationChartQuery(
                    start=start,
                    end=end,
                    adjust=Adjust.QFQ,
                    activeMetric=Metric.PE,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - 个股叠加是锦上添花，失败不影响主图
            logger.warning("个股叠加序列不可用 code=%s err=%s", code, exc)
            warnings.append(f"个股 {code} 的叠加数据本次不可用")
            return None
        points = [
            OverlayPoint(
                date=p.date,
                close=float(p.price) if p.price not in (None, "") else None,
                pe=float(p.pe) if p.pe not in (None, "") else None,
                pb=float(p.pb) if p.pb not in (None, "") else None,
            )
            for p in data.points
        ]
        if not points:
            warnings.append(f"个股 {code} 在区间内没有数据")
            return None
        return OverlaySeries(
            code=data.stock.code, name=data.stock.name, kind="stock", points=points
        )

    # -------------------------------------------------------------- 后台回填
    def _kick_backfill(self) -> None:
        """启动后台回填线程（幂等：已有线程在跑就直接返回）。"""
        with self._backfill_guard:
            if self._backfill_thread is not None and self._backfill_thread.is_alive():
                return
            thread = threading.Thread(
                target=self._run_backfill,
                name="sector-backfill",
                daemon=True,
            )
            self._backfill_thread = thread
            thread.start()

    def _run_backfill(self) -> None:
        """把估值底座补到最近交易日，并把各板块指数补齐。

        独立线程 + 独立会话：不占用请求上下文，失败只记日志，
        下一轮请求会再次触发（进程内互斥靠 ``_backfill_lock``）。
        """
        from app.db.session import Database
        from app.config import get_settings

        database = Database(get_settings())
        try:
            with database.session() as session:
                cache = MarketCacheRepository(session)
                if cache.get(_BACKFILL_LOCK_KEY, _BACKFILL_LOCK_HOURS) is not None:
                    return
            with database.session() as session:
                MarketCacheRepository(session).put(
                    _BACKFILL_LOCK_KEY, {"pid": id(self)}
                )
                session.commit()
                # 末端 + 历史按年推进：一轮里能补几段就补几段，避免让用户
                # 自己刷新五次才看到 5 年估值。最多 8 轮防上游异常时无限跑。
                written = 0
                for _ in range(_BACKFILL_MAX_ROUNDS):
                    count = self._backfill_once(session)
                    if not count:
                        break
                    written += count
                filled = self._warm_sector_index(session)
                # 底座有新数据时聚合结果已经按日失效，必须整轮重算；
                # 没有任何新数据就只补还算不出来的板块，避免每次空转 20 秒
                self._warm_sector_valuation(session, force=bool(written))
        except Exception:  # noqa: BLE001 - 后台任务不能把异常抛到请求线程
            logger.exception("板块估值后台回填失败")
        finally:
            # 主动释放：只靠 TTL 回收会让跑完的任务把锁再占十几分钟，
            # 这段时间里新进程/新请求都以为还有人在跑
            try:
                with database.session() as session:
                    MarketCacheRepository(session).delete(_BACKFILL_LOCK_KEY)
                    session.commit()
            except Exception:  # noqa: BLE001
                logger.warning("释放板块回填锁失败，等 TTL 自动过期")
            database.dispose()

    def _warm_sector_valuation(self, session: Session, force: bool = False) -> None:
        """把全部行业的估值聚合算到本地最新交易日。

        聚合只读本地底座，不回源；预热之后列表的「估值可用」标记与详情首屏
        都是即时的，不必等用户逐个点开。
        """
        repo = SectorRepository(session)
        base_first, base_last = repo.valuation_coverage()
        if base_last is None or base_first is None:
            return
        start = max(
            date.fromisoformat(base_first),
            date.today() - timedelta(days=_calendar_span(SECTOR_DEFAULT_DAYS)),
        )
        end = date.fromisoformat(base_last)
        if start > end:
            return

        boards_all = repo.board_names()
        done = 0
        for row in repo.list_catalog():
            if not force and row.valuation_end and row.valuation_end >= base_last:
                continue
            try:
                rows, _ = self._sync_valuation(session, row, start, end, [], boards_all)
                if rows:
                    done += 1
            except Exception:  # noqa: BLE001 - 单个行业失败不能拖垮整轮预热
                logger.exception("板块估值预热失败 code=%s", row.code)
                session.rollback()
        if done:
            logger.info("板块估值预热完成，本次计算 %s 个行业", done)

    def _backfill_once(self, session: Session) -> int:
        """把估值底座补一段，返回本次写入的交易日数量。

        两个方向，优先级从近到远：

        1. **末端**：补到最近交易日（列表页涨跌幅/最新估值最需要）；
        2. **历史**：末端齐了以后，每轮向前补约一年，直到覆盖 ``SECTOR_MAX_DAYS``。
           旧实现只按 ``SECTOR_DEFAULT_DAYS``（250 交易日 ≈ 402 天）回填，
           于是 3/5 年区间的 PE/PB 只剩最近一年，指数曲线却是全的。

        边拉边落，但**按完整交易日**写：一页 1 万行覆盖约 2.2 个交易日，
        页边界会把某一天切成两半。若按页直接整日替换，后半页会把前半页刚写的
        行删掉，落库结果只有半天的成分股（实测 2026-11-26 只剩 128/188 行），
        基于它算出来的板块加权 PE/PB 全是错的。
        因此这里留一个缓冲区：只有确认某一天已经过去（出现更晚的日期）才落库。
        """
        today = date.today()
        required = required_last_trading_day(today, datetime.now())
        repo = SectorRepository(session)
        base_first, base_last = repo.valuation_coverage()
        target_start = today - timedelta(days=_calendar_span(_HISTORY_TARGET_DAYS))

        # 空库先从最近一年起步，避免首轮就拉 629 页 / 628 万行
        tail_start: Optional[date] = None
        tail_end: Optional[date] = None
        if base_last is None:
            tail_start = today - timedelta(days=_calendar_span(_BACKFILL_CHUNK_DAYS))
            tail_end = today
        elif date.fromisoformat(base_last) < required:
            last = date.fromisoformat(base_last)
            # 末端的几天可能因当日数据未发布而缺失，回退两天重取，整日替换是幂等的
            tail_start = max(target_start, last - timedelta(days=2))
            # 老库可能落后好几年：末端同样按段推进，不做一次性全区间拉取
            tail_end = min(
                today, tail_start + timedelta(days=_calendar_span(_BACKFILL_CHUNK_DAYS))
            )

        history_start: Optional[date] = None
        history_end: Optional[date] = None
        if tail_start is None and base_first is not None:
            first = date.fromisoformat(base_first)
            if first > target_start:
                history_end = first - timedelta(days=1)
                history_start = max(
                    target_start,
                    history_end - timedelta(days=_calendar_span(_BACKFILL_CHUNK_DAYS)),
                )

        if tail_start is None and history_start is None:
            return 0
        if tail_start is not None:
            assert tail_end is not None
            start, end, direction = tail_start, tail_end, "末端"
        else:
            assert history_start is not None and history_end is not None
            start, end, direction = history_start, history_end, "历史"

        buffer: Dict[str, List] = {}
        stats = {"rows": 0, "days": 0}

        def flush(day: str) -> None:
            rows = buffer.pop(day, None)
            if not rows:
                return
            repo.replace_day(day, rows)
            stats["days"] += 1
            stats["rows"] += len(rows)

        def handle(batch) -> None:
            if not batch:
                return
            for item in batch:
                day = item.trade_date
                if buffer and day not in buffer:
                    # 出现了新的一天，说明缓冲里更早的交易日已经收全
                    for older in [d for d in buffer if d < day]:
                        flush(older)
                buffer.setdefault(day, []).append(item)
            session.commit()

        self.provider.fetch_valuation(start, end, on_page=handle)
        for day in sorted(buffer):
            flush(day)
        session.commit()

        first, last = repo.valuation_coverage()
        logger.info(
            "板块估值底座[%s]区间 %s~%s 已写入（本次 %s 行 / %s 天，现有 %s~%s）",
            direction,
            start,
            end,
            stats["rows"],
            stats["days"],
            first,
            last,
        )
        return stats["days"]

    def _warm_sector_index(self, session: Session) -> int:
        """把全部行业的板块指数补到最近交易日。

        列表页的涨跌幅要靠它：只补估值不补指数的话，用户会看到满屏「—」。
        逐个行业按年补齐，失败只跳过该行业，不影响其它板块。
        """
        if self.turnover_provider is None:
            return 0
        repo = SectorRepository(session)
        ohlcv = DailyOhlcvRepository(session)
        today = date.today()
        required = required_last_trading_day(today, datetime.now())
        start = today - timedelta(days=_calendar_span(SECTOR_DEFAULT_DAYS))

        filled = 0
        for row in repo.list_catalog():
            _, last = ohlcv.coverage("SECTOR", row.code)
            if last is not None and last >= required:
                continue
            try:
                if self._ensure_series(session, "SECTOR", row.code, row.name, start, []):
                    session.commit()
                    filled += 1
            except SectorDataSourceError as exc:
                logger.warning("板块指数预热跳过 %s：%s", row.code, exc)
            time.sleep(0.2)
        if filled:
            logger.info("板块指数预热完成，本次补齐 %s 个行业", filled)
        return filled


#: 大盘对照指数的中文名（只列前端会用到的几个）
_MARKET_NAMES = {
    "SH000001": "上证指数",
    "SZ399001": "深证成指",
    "SZ399106": "深证综指",
    "SH000300": "沪深300",
    "SH000905": "中证500",
    "SZ399006": "创业板指",
}


def _count_weekdays(start: date, end: date) -> int:
    """区间内的工作日数量（用来判断聚合结果是否已覆盖区间）。"""
    if end < start:
        return 0
    days = (end - start).days + 1
    return sum(1 for i in range(days) if (start + timedelta(days=i)).weekday() < 5)
