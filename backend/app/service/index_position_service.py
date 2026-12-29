"""指数位置业务逻辑。

用途: 组装「大盘 → 指数位置」视图：指数 PE 历史 + 当日 PB / 股息率快照 +
      10 年期国债收益率，计算全历史与滚动 3/5/10 年分位、估值带与股债利差，
      并支持用户自选时间区间。
模块: service.index_position
作者: WorkBuddy
创建/更新时间: 2026-12-29
依赖: app.datasource.index_valuation, app.datasource.treasury, app.domain.valuation

口径说明:
    - PE 只取中证官网的**滚动市盈率**历史（2011-06-28 起），快照里的静态
      市盈率不参与计算，避免两种口径混进一条序列；
    - PB / 股息率只有当日快照，因此这两项**没有历史分位**，只能给当前值，
      其历史自启用之日起逐日累积；
    - 分位口径沿用 ``domain.valuation``：线性插值分位、``小于当前值的样本数
      / (n-1)``，与个股估值带完全一致；
    - 指数 PE 不做 IQR 去极值：2015 年那样的高点是真实历史位置，剔掉会让
      "历史高位"永远显示不到；
    - 自选区间：以**区间末交易日**为锚点计算全历史/近 10、5、3 年分位，并
      额外给出「自选区间」窗口；图表只画区间内的点；PB / 股息率 / 国债收益率
      取不晚于区间末日的最新值，取不到就留空并提示。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.datasource.index_valuation import (
    INDEXES,
    IndexValuationDataSource,
    IndexValuationDataSourceError,
)
from app.datasource.treasury import TreasuryDataSourceError, TreasuryYieldDataSource
from app.domain.valuation import compute_bands, percentile_of, zscore
from app.dto.index_position import (
    IndexPositionData,
    IndexPositionMeta,
    PositionBands,
    PositionPoint,
    PositionWindow,
)
from app.errors import InvalidParamError, NoDataError
from app.repository.index_position_repo import (
    IndexValuationRepository,
    TreasuryYieldRepository,
)
from app.repository.market_cache_repo import MarketCacheRepository

logger = logging.getLogger(__name__)

_DISCLAIMER = (
    "指数估值与国债收益率来自公开接口，可能延迟或存在缺失；"
    "历史分位是对过去的统计描述，不构成对未来走势的判断，也不构成投资建议。"
)

#: 估值带分位点（与个股估值带保持一致）
_HIGH_PERCENTILE = Decimal("0.8")
_LOW_PERCENTILE = Decimal("0.2")

#: 回看窗口（年）。None 表示全历史。
_WINDOWS: Tuple[Tuple[str, Optional[int]], ...] = (
    ("全历史", None),
    ("近 10 年", 10),
    ("近 5 年", 5),
    ("近 3 年", 3),
)

#: 各类数据的回源间隔（小时）
_PE_TTL_HOURS = 12.0
_SNAPSHOT_TTL_HOURS = 6.0
_TREASURY_TTL_HOURS = 12.0

#: 国债收益率回补起点（与 PE 序列起点对齐，避免拉回 1990 年以来的全量）
_TREASURY_START = date(2011, 1, 1)

#: 图表点上限（全历史约 3800 点，抽稀到这个量级足够看趋势）
_POINTS_LIMIT = 1500

_PE_SOURCE = "csindex:pe（滚动市盈率历史）"
_SNAPSHOT_SOURCE = "csindex:snapshot（当日 PB / 股息率）"
_TREASURY_SOURCE = "eastmoney:treasury-yield（10 年期国债收益率）"


def _fmt(value: Optional[Decimal], digits: int = 2) -> Optional[str]:
    """Decimal → 定长字符串；None 透传。"""
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return str(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _pct(value: Optional[Decimal]) -> Optional[str]:
    """0~1 的分位 → 百分数字符串（保留两位）。"""
    if value is None:
        return None
    return _fmt(value * Decimal(100), 2)


def _thin(points: List[PositionPoint], limit: int) -> List[PositionPoint]:
    """等间隔抽稀，始终保留首尾点。"""
    n = len(points)
    if n <= limit or limit < 2:
        return points
    step = (n - 1) / (limit - 1)
    out = [points[int(round(i * step))] for i in range(limit)]
    out[-1] = points[-1]
    return out


class IndexPositionService:
    """指数位置组装。

    Args:
        valuation_provider: 中证指数估值数据源。
        treasury_provider: 国债收益率数据源。
    """

    def __init__(
        self,
        valuation_provider: IndexValuationDataSource,
        treasury_provider: TreasuryYieldDataSource,
    ) -> None:
        self.valuation_provider = valuation_provider
        self.treasury_provider = treasury_provider

    # ------------------------------------------------------------------ 对外
    def position(
        self,
        session: Session,
        index_code: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> IndexPositionData:
        """组装某指数的位置分析结果。

        Args:
            session: 数据库会话（由调用方管理事务边界）。
            index_code: ``000300`` / ``000905`` / ``000906`` / ``000001`` / ``000688``。
            start: 自选区间起点 ``YYYY-MM-DD``（含），可空。
            end: 自选区间终点 ``YYYY-MM-DD``（含），可空。

        Raises:
            InvalidParamError: 指数代码不支持、起止颠倒或区间内无数据。
            NoDataError: 本地无 PE 序列且上游也取不到。
        """
        if index_code not in INDEXES:
            raise InvalidParamError(
                "不支持的指数代码：" + index_code[:16] + "；可选：" + "、".join(INDEXES)
            )
        if start and end and start > end:
            raise InvalidParamError("起始日期不能晚于结束日期")

        warnings: List[str] = []
        fetched = self._sync(session, index_code, warnings)

        repo = IndexValuationRepository(session)
        rows = repo.load_series(index_code)
        pe_series: List[Tuple[str, Decimal]] = [
            (r.trade_date, r.pe_ttm)
            for r in rows
            if r.pe_ttm is not None and r.pe_ttm > 0
        ]
        if not pe_series:
            raise NoDataError(
                f"{INDEXES[index_code]}（{index_code}）暂无 PE 序列",
                detail={"code": index_code},
            )

        range_mode = bool(start or end)
        low = start or pe_series[0][0]
        high = end or pe_series[-1][0]
        in_range = [item for item in pe_series if low <= item[0] <= high]
        if not in_range:
            raise InvalidParamError("所选区间内没有可用的 PE 数据，请调整起止日期")

        anchor_day, current_pe = in_range[-1]
        if range_mode and anchor_day != pe_series[-1][0]:
            warnings.append(
                f"当前展示的是区间末交易日 {anchor_day} 的数值，不是最新交易日"
            )

        # 标准窗口以区间末交易日为锚点，只用该日之前的样本
        upto = [item for item in pe_series if item[0] <= anchor_day]
        windows = self._windows(upto, current_pe, anchor_day)
        if range_mode:
            windows.append(self._window("自选区间", None, in_range, current_pe))

        # 估值带始终按全历史给，作为图上的固定参考线
        bands = compute_bands(
            [pe for _, pe in pe_series],
            high_percentile=_HIGH_PERCENTILE,
            low_percentile=_LOW_PERCENTILE,
            drop_non_positive=True,
            iqr_k=None,
            stride=1,
        )

        pb_row = next((r for r in reversed(rows) if r.pb is not None and r.trade_date <= high), None)
        dy_row = next(
            (r for r in reversed(rows) if r.dividend_yield is not None and r.trade_date <= high),
            None,
        )
        treasury = TreasuryYieldRepository(session).on_or_before(high)

        pb = pb_row.pb if pb_row else None
        dy = dy_row.dividend_yield if dy_row else None
        yield_10y = treasury.yield_10y if treasury else None
        erp = dy - yield_10y if dy is not None and yield_10y is not None else None
        if dy is None:
            warnings.append(
                ("该区间内暂无股息率快照，股债利差未计算" if range_mode else "暂无股息率快照，股债利差未计算")
            )
        if yield_10y is None:
            warnings.append(
                (
                    "该区间内暂无 10 年期国债收益率，股债利差未计算"
                    if range_mode
                    else "暂无 10 年期国债收益率，股债利差未计算"
                )
            )
        elif dy is not None and dy_row and treasury and treasury.trade_date != dy_row.trade_date:
            warnings.append(
                f"股息率（{dy_row.trade_date}）与国债收益率（{treasury.trade_date}）"
                "不在同一交易日，股债利差为近似值"
            )
        if pb is None:
            warnings.append("PB 仅有当日快照，历史自启用之日起累积，暂无分位")

        points = _thin(
            [
                PositionPoint(
                    date=r.trade_date,
                    pe=float(r.pe_ttm) if r.pe_ttm is not None else None,
                    pb=float(r.pb) if r.pb is not None else None,
                    dividendYield=float(r.dividend_yield) if r.dividend_yield is not None else None,
                )
                for r in rows
                if low <= r.trade_date <= high
            ],
            _POINTS_LIMIT,
        )

        return IndexPositionData(
            code=index_code,
            name=INDEXES[index_code],
            pe=_fmt(current_pe),
            pb=_fmt(pb),
            dividendYield=_fmt(dy),
            yield10y=_fmt(yield_10y, 4),
            erp=_fmt(erp),
            bands=PositionBands(
                high=_fmt(bands.high), avg=_fmt(bands.avg), low=_fmt(bands.low)
            ),
            windows=windows,
            points=points,
            meta=IndexPositionMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                tradeDate=anchor_day,
                startDate=pe_series[0][0],
                rangeStart=low if range_mode else None,
                rangeEnd=high if range_mode else None,
                pbDate=pb_row.trade_date if pb_row else None,
                treasuryDate=treasury.trade_date if treasury else None,
                peSource=_PE_SOURCE,
                snapshotSource=_SNAPSHOT_SOURCE,
                treasurySource=_TREASURY_SOURCE,
                bandMethod="分位数 P80 / P20（中位线取两者中点）",
                highPercentile=str(_HIGH_PERCENTILE),
                lowPercentile=str(_LOW_PERCENTILE),
                sampleSize=bands.sample_size,
                fromCache=not fetched,
                warnings=warnings,
                disclaimer=_DISCLAIMER,
            ),
        )

    # ------------------------------------------------------------------ 同步
    def _sync(self, session: Session, index_code: str, warnings: List[str]) -> bool:
        """按缓存判定回源并落库，返回本次是否发生过回源。"""
        cache = MarketCacheRepository(session)
        repo = IndexValuationRepository(session)
        fetched = False

        pe_key = f"index-position:pe:{index_code}"
        if cache.get(pe_key, _PE_TTL_HOURS) is None:
            try:
                points = self.valuation_provider.fetch_pe_history(index_code)
                if points:
                    repo.upsert_pe_history(
                        index_code, [(p.trade_date, p.pe) for p in points]
                    )
                    cache.put(pe_key, {"latest": points[-1].trade_date, "rows": len(points)})
                    fetched = True
                else:
                    warnings.append("指数 PE 历史本次返回为空，展示的是本地已有序列")
            except IndexValuationDataSourceError as exc:
                logger.warning("指数 PE 历史不可用 code=%s err=%s", index_code, exc)
                warnings.append("指数 PE 历史本次未能回源，展示的是本地已有序列")

        # 快照缓存 payload 记下覆盖的指数清单：清单扩容后旧缓存立刻失效，
        # 否则在 TTL 内新指数（如后来加入的上证指数）的 PB / 股息率会一直是空
        snapshot_key = "index-position:snapshot"
        covered = sorted(INDEXES)
        cached_snapshot = cache.get(snapshot_key, _SNAPSHOT_TTL_HOURS)
        snapshot_fresh = (
            isinstance(cached_snapshot, dict) and cached_snapshot.get("codes") == covered
        )
        if not snapshot_fresh:
            try:
                snapshots = self.valuation_provider.fetch_snapshot()
                if snapshots:
                    repo.upsert_snapshot(
                        [
                            (s.index_code, s.trade_date, s.pb, s.dividend_yield)
                            for s in snapshots
                        ]
                    )
                    cache.put(
                        snapshot_key,
                        {"tradeDate": snapshots[0].trade_date, "codes": covered},
                    )
                    fetched = True
                else:
                    warnings.append("PB / 股息率快照本次返回为空，展示的是本地已有值")
            except IndexValuationDataSourceError as exc:
                logger.warning("指数估值快照不可用 err=%s", exc)
                warnings.append("PB / 股息率快照本次未能回源，展示的是本地已有值")

        treasury_key = "index-position:treasury"
        if cache.get(treasury_key, _TREASURY_TTL_HOURS) is None:
            try:
                points = self.treasury_provider.fetch_history(_TREASURY_START)
                if points:
                    TreasuryYieldRepository(session).upsert_many(
                        [(p.trade_date, p.yield_10y) for p in points],
                        "eastmoney:treasury-yield",
                    )
                    cache.put(treasury_key, {"latest": points[-1].trade_date})
                    fetched = True
            except TreasuryDataSourceError as exc:
                logger.warning("国债收益率不可用 err=%s", exc)
                warnings.append("10 年期国债收益率本次未能回源，展示的是本地已有值")

        return fetched

    # ------------------------------------------------------------------ 分位
    def _windows(
        self,
        pe_series: Sequence[Tuple[str, Decimal]],
        current_pe: Decimal,
        anchor_day: str,
    ) -> List[PositionWindow]:
        """按全历史 / 近 10、5、3 年分别计算分位与估值带。"""
        anchor = date.fromisoformat(anchor_day)
        out: List[PositionWindow] = []
        for label, years in _WINDOWS:
            if years is None:
                window = list(pe_series)
            else:
                floor = (anchor - timedelta(days=int(years * 365.25))).isoformat()
                window = [item for item in pe_series if item[0] >= floor]
            out.append(self._window(label, years, window, current_pe))
        return out

    def _window(
        self,
        label: str,
        years: Optional[int],
        window: Sequence[Tuple[str, Decimal]],
        current_pe: Decimal,
    ) -> PositionWindow:
        """计算单个窗口的分位、z 值与高低估线。"""
        values = sorted(pe for _, pe in window)
        bands = compute_bands(
            [pe for _, pe in window],
            high_percentile=_HIGH_PERCENTILE,
            low_percentile=_LOW_PERCENTILE,
            drop_non_positive=True,
            iqr_k=None,
            stride=1,
        )
        return PositionWindow(
            label=label,
            years=years,
            percentile=_pct(percentile_of(current_pe, values)),
            zscore=_fmt(zscore(current_pe, values), 2),
            high=_fmt(bands.high),
            low=_fmt(bands.low),
            sampleSize=len(values),
        )
