"""大盘数据业务逻辑。

用途: 把数据源的原始行情组装成「大盘数据」视图需要的结构：
      指数卡片（格式化字符串）+ 选中指数分时 + 近 N 日日线 + 横向汇总；
      以及「量能」视图的沪深两市逐日成交量/成交额（含个股叠加）。
模块: service.market
作者: WorkBuddy
创建/更新时间: 2026-11-27
依赖: app.datasource.market, app.datasource.turnover, app.dto.market

设计说明:
    - 格式化统一在这里做，DTO 只承载结果 —— 前端拿到就能直接渲染，不做运算；
    - 涨跌方向（up/down/flat）也在这里判定，避免前端各自比较出现不一致；
    - 成交额/成交量的单位换算只做一次（元 → 亿元、手 → 亿手），
      前端不再乘除，避免量级错误在多个地方重复出现；
    - 当日快照**不落库**（几分钟就失效，没有回看价值）；但**逐日量能序列要落库**，
      因为 1–5 年历史每次回源既慢又容易被上游限流，且历史数据不会变，
      只需增量补末端。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, List, Optional, Sequence

from app.datasource.market import (
    DEFAULT_CODE,
    INDEXES,
    KLINE_PERIODS,
    MarketDataProvider,
    MarketDataSourceError,
)
from app.datasource.turnover import TurnoverDataProvider, TurnoverDataSourceError
from app.dto.market import (
    DailyBar,
    DailySeries,
    IntradayPoint,
    IntradaySeries,
    MarketIndexItem,
    MarketKline,
    MarketKlineMeta,
    MarketMeta,
    MarketOverview,
    MarketSummary,
    MarketTurnover,
    TurnoverMeta,
    TurnoverPoint,
)
from app.repository.daily_ohlcv_repo import DailyOhlcvRepository

logger = logging.getLogger(__name__)

_DISCLAIMER = "大盘数据来自公开行情接口，可能延迟或存在缺失，仅供参考，不构成投资建议。"

#: 量能图里代表两个市场成交额的指数。
#: 沪市用上证指数（覆盖沪市全部），深市用**深证综指**（覆盖深市全部）；
#: 不能用深证成指——它只统计 500 只成分股，成交额会明显偏小。
TURNOVER_INDEXES: Dict[str, str] = {"SH000001": "沪市", "SZ399106": "深市"}

#: 量能图可选年数
TURNOVER_MIN_YEARS = 1
TURNOVER_MAX_YEARS = 5

_TURNOVER_DISCLAIMER = (
    "成交量为沪深两市合计（股折算为亿手），成交额为两市合计；"
    "数据来自公开行情接口，与交易所口径可能存在差异，仅供参考。"
)

#: 单次返回的日线根数上限（前端图表再长就看不清了）
MAX_DAYS = 250
MIN_DAYS = 20


def _fmt(value: Optional[Decimal], digits: int = 2, signed: bool = False) -> str:
    """把 Decimal 格式化成固定小数位的字符串；None 统一给 ``-``。

    Args:
        value: 原始数值。
        digits: 小数位。
        signed: 正数是否补 ``+``（涨跌额需要）。
    """
    if value is None:
        return "-"
    quantum = Decimal(1).scaleb(-digits)
    text = f"{value.quantize(quantum, rounding=ROUND_HALF_UP):.{digits}f}"
    if signed and value > 0:
        text = "+" + text
    return text


def _to_float(value: Optional[Decimal], digits: int = 2) -> Optional[float]:
    """Decimal → float（图表用），保留指定小数位。"""
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return float(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _direction(change_pct: Optional[Decimal]) -> str:
    """涨跌方向。缺失时按平盘处理，不猜。"""
    if change_pct is None:
        return "flat"
    if change_pct > 0:
        return "up"
    if change_pct < 0:
        return "down"
    return "flat"


def _in_yi(value: Optional[Decimal]) -> str:
    """元 → 亿元（两位小数）。"""
    if value is None:
        return "-"
    return _fmt(value / Decimal("100000000"), 2)


def _dec_text(value: Optional[str]) -> Optional[Decimal]:
    """数据库里的十进制字符串 → Decimal；空值给 None（不要当 0）。"""
    if value is None or value == "":
        return None
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return None


def _sum_dec(left: Optional[str], right: Optional[str]) -> Optional[Decimal]:
    """两个市场的量相加。

    任一侧缺失就整体返回 None —— 拿半天数据冒充全天，会让图上出现
    一根莫名其妙腰斩的柱子，比留空更糟。
    """
    a, b = _dec_text(left), _dec_text(right)
    if a is None or b is None:
        return None
    return a + b


def required_last_trading_day(today: date, now: datetime) -> date:
    """估算「本地缓存应当覆盖到的最近交易日」。

    - 周末：回退到上周五；
    - 工作日 15:00 之前：当日行情还没走完，只要求覆盖到上一个工作日；
    - 工作日 15:00 之后：要求覆盖到当天。

    与 ``chart_service.expected_last_trading_day`` 的差别：那个函数对"今天"
    一律保守地取昨天（图表是收盘价，盘中不完整）；量能图在收盘后当天数据
    已经可用，要求到当天才能让用户看到最新一根，否则每天都要等第二天。
    """
    anchor = today
    if now.hour < 15:
        anchor -= timedelta(days=1)
    while anchor.weekday() >= 5:
        anchor -= timedelta(days=1)
    return anchor


class MarketService:
    """大盘数据组装。

    Args:
        provider: 大盘行情数据源（当日快照/分时/日线）。
        turnover_provider: 量能序列数据源（同花顺，按年取）；不传则量能接口不可用。
    """

    def __init__(
        self,
        provider: MarketDataProvider,
        turnover_provider: Optional[TurnoverDataProvider] = None,
    ) -> None:
        self.provider = provider
        self.turnover_provider = turnover_provider

    def overview(self, code: str = DEFAULT_CODE, days: int = 60) -> MarketOverview:
        """组装大盘概览。

        Args:
            code: 选中指数代码（须在 ``INDEXES`` 中）。
            days: 日线根数，会被夹到 ``[MIN_DAYS, MAX_DAYS]``。

        Raises:
            MarketDataSourceError: 上游不可用；由控制器转成 503。
        """
        selected = code if code in INDEXES else DEFAULT_CODE
        days = max(MIN_DAYS, min(int(days), MAX_DAYS))

        quotes = self.provider.fetch_quotes()
        trade_date, pre_close, points = self.provider.fetch_intraday(selected)

        # 日线属于"锦上添花"：拿不到时页面仍应展示当日快照与分时，
        # 只在 meta.warnings 里如实说明，不把整页打成 503。
        warnings: List[str] = []
        try:
            bars = self.provider.fetch_daily(selected, days)
        except MarketDataSourceError as exc:
            logger.warning("大盘日线不可用，已降级 code=%s err=%s", selected, exc)
            bars = []
            warnings.append("近 %d 日日线暂不可用（上游未响应），当日快照与分时不受影响" % days)

        items: List[MarketIndexItem] = []
        for quote in quotes:
            amplitude: Optional[Decimal] = None
            if quote.high is not None and quote.low is not None and quote.pre_close:
                amplitude = (quote.high - quote.low) / quote.pre_close * Decimal(100)
            items.append(
                MarketIndexItem(
                    code=quote.code,
                    name=quote.name,
                    price=_fmt(quote.price),
                    change=_fmt(quote.change, signed=True),
                    changePct=_fmt(quote.change_pct, signed=True),
                    open=_fmt(quote.open),
                    high=_fmt(quote.high),
                    low=_fmt(quote.low),
                    preClose=_fmt(quote.pre_close),
                    amplitude=_fmt(amplitude),
                    volume=_fmt(
                        quote.volume / Decimal("100000000") if quote.volume is not None else None
                    ),
                    amount=_in_yi(quote.amount),
                    direction=_direction(quote.change_pct),
                )
            )

        summary = self._summary(quotes)

        # 数据源自动切换/陈旧缓存的提示如实透传到页面
        drain = getattr(self.provider, "drain_warnings", None)
        if drain is not None:
            warnings.extend(drain())

        return MarketOverview(
            selected=selected,
            indexes=items,
            intraday=IntradaySeries(
                date=trade_date,
                preClose=_to_float(pre_close),
                points=[
                    IntradayPoint(
                        time=p.time,
                        price=float(p.price),
                        avgPrice=_to_float(p.avg_price),
                        volume=_to_float(p.volume, 0),
                    )
                    for p in points
                ],
            ),
            daily=DailySeries(
                days=days,
                bars=self._to_daily_bars(bars),
            ),
            summary=summary,
            meta=MarketMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                tradeDate=trade_date,
                source=self._source_label("quotes", "intraday"),
                cacheTtlSeconds=20,
                isSample=False,
                warnings=warnings,
                disclaimer=_DISCLAIMER,
            ),
        )

    def _source_label(self, *keys: str) -> str:
        """把实际命中的厂商拼进 source，便于核对是否发生自动切换。"""
        sources = getattr(self.provider, "last_sources", None) or {}
        hits = [sources.get(k) for k in keys]
        hits = [h for h in hits if h]
        if not hits:
            return self.provider.name
        unique = list(dict.fromkeys(hits))
        return "+".join(unique)

    @staticmethod
    def _to_daily_bars(bars: Sequence) -> List[DailyBar]:
        """数据源 K 线 → DTO（成交量统一折算为亿手）。"""
        return [
            DailyBar(
                date=b.trade_date,
                open=float(b.open or b.close or 0),
                close=float(b.close or b.open or 0),
                high=float(b.high or b.close or 0),
                low=float(b.low or b.close or 0),
                volume=_to_float(
                    b.volume / Decimal("100000000") if b.volume is not None else None
                ),
            )
            for b in bars
        ]

    def kline(
        self,
        code: str = DEFAULT_CODE,
        period: str = "day",
        limit: int = 60,
        *,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> MarketKline:
        """取选中指数的日/周/月 K 线，支持按自定义起止日期或最近 N 根。

        Args:
            code: 指数代码（须在 ``INDEXES`` 中）。
            period: ``day`` / ``week`` / ``month``。
            limit: K 线根数，夹到 ``[20, 1000]``（区间模式下仅作上游取数保护）。
            start: 起始日期 ``YYYY-MM-DD``（含）。
            end: 结束日期 ``YYYY-MM-DD``（含）。

        Raises:
            MarketDataSourceError: 所有上游均不可用且无缓存。
        """
        selected = code if code in INDEXES else DEFAULT_CODE
        period = period if period in KLINE_PERIODS else "day"
        limit = max(20, min(int(limit), 1000))
        range_mode = bool(start or end)

        drain = getattr(self.provider, "drain_warnings", None)
        try:
            bars = self.provider.fetch_bars(
                selected, period, limit, start=start, end=end
            )
        except MarketDataSourceError:
            if drain is not None:
                drain()
            raise
        warnings = drain() if drain is not None else []
        out = self._to_daily_bars(bars)
        if range_mode and not out:
            warnings.append("所选时间段内没有可用的 K 线数据，请调整起止日期")
        elif range_mode and start and out and out[0].date > start:
            gap = (date.fromisoformat(out[0].date) - date.fromisoformat(start)).days
            if gap <= 7:
                warnings.append(f"起始日期 {start} 非交易日，已展示其后首个交易日")
            else:
                warnings.append(
                    f"上游历史最早可追溯至 {out[0].date}，{start} 之前暂无数据"
                )

        return MarketKline(
            code=selected,
            name=INDEXES[selected]["name"],
            period=period,  # type: ignore[arg-type]
            limit=max(6000, len(out)) if range_mode else limit,
            start=start,
            end=end,
            rangeFrom=out[0].date if out else None,
            rangeTo=out[-1].date if out else None,
            bars=out,
            meta=MarketKlineMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                code=selected,
                period=period,  # type: ignore[arg-type]
                source=self._source_label("bars:" + period),
                warnings=warnings,
                disclaimer=_DISCLAIMER,
            ),
        )

    # ------------------------------------------------------------------ 量能序列
    def turnover(
        self,
        session,
        years: int = 3,
        overlay_code: Optional[str] = None,
    ) -> MarketTurnover:
        """组装沪深两市逐日量能序列，可叠加个股成交额。

        数据落库在 ``daily_ohlcv``，按"缺哪年补哪年"增量更新：
        切到更长区间时补更早的年份，隔天打开时补末端，已覆盖则零网络。

        Args:
            session: 数据库会话（本地缓存读写）。
            years: 回看年数，夹到 ``[1, 5]``。
            overlay_code: 叠加的个股代码（6 位数字），None 表示不叠加。

        Raises:
            MarketDataSourceError: 数据源不可用且本地也没有缓存。
        """
        if self.turnover_provider is None:
            raise MarketDataSourceError("量能数据源未配置")

        years = max(TURNOVER_MIN_YEARS, min(int(years), TURNOVER_MAX_YEARS))
        today = date.today()
        start = today - timedelta(days=365 * years)
        required = required_last_trading_day(today, datetime.now())
        repo = DailyOhlcvRepository(session)

        warnings: List[str] = []
        fetched = False
        targets = [("INDEX", code) for code in TURNOVER_INDEXES]
        if overlay_code:
            targets.append(("STOCK", overlay_code))

        for kind, code in targets:
            try:
                if self._ensure_covered(repo, kind, code, start, required, today):
                    fetched = True
            except TurnoverDataSourceError as exc:
                logger.warning("量能缓存更新失败 kind=%s code=%s err=%s", kind, code, exc)
                first, _ = repo.coverage(kind, code)
                if first is None:
                    raise MarketDataSourceError(
                        f"量能数据暂不可用（{code}）：{exc}"
                    ) from exc
                warnings.append(f"{code} 本次未能增量更新，展示的是本地已有数据")

        points = self._assemble(repo, start, today, overlay_code, warnings, self._today_snapshot())

        return MarketTurnover(
            points=points,
            overlayCode=overlay_code,
            meta=TurnoverMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                years=years,
                start=start.isoformat(),
                end=today.isoformat(),
                source=self.turnover_provider.name,
                indexCodes=list(TURNOVER_INDEXES),
                # 只有完全没回源才算"纯缓存"；补过一天也算回源过
                fromCache=not fetched,
                warnings=warnings,
                disclaimer=_TURNOVER_DISCLAIMER,
            ),
        )

    def _ensure_covered(
        self,
        repo: DailyOhlcvRepository,
        kind: str,
        code: str,
        start: date,
        required: date,
        today: date,
    ) -> bool:
        """确保本地覆盖 ``[start, required]``，返回本次是否发生回源。

        只补缺的年份：同花顺按年分文件，一年一次请求天然幂等，
        重复拉同一年不会产生重复行（仓储层按主键 upsert）。
        """
        first, last = repo.coverage(kind, code)
        need: set[int] = set()

        if first is None:
            # 本地完全没有：整段都缺
            need.update(range(start.year, today.year + 1))
        else:
            # 起点按**年份**比较，不按精确日期：取数是按年整段拉的，
            # 用日期比较会因为"库里第一条是 1 月 3 日、start 是 12 月 1 日"
            # 这种跨年边界差一天就每次重拉整年。
            if first.year > start.year:
                need.update(range(start.year, first.year + 1))
            if last is None or last < required:
                # 末端要精确：必须覆盖到最近一个交易日
                need.update(range((last or start).year, today.year + 1))

        if not need:
            return False

        rows = self.turnover_provider.fetch_years(kind, code, sorted(need))
        repo.upsert_many(kind, code, rows, self.turnover_provider.name)
        return True

    def _today_snapshot(self) -> Dict[str, object]:
        """取当日两市快照，用于补最后一根。

        同花顺的年度文件在收盘后一段时间内，当天那行的成交额仍可能是空的
        （成交量有、成交额没填），而快照接口是实时的。这里只在**内存里**补
        最后一个点，不落库 —— 当日数据明天就变成历史，落库反而会留下
        一个"当时快照"的错误值。
        """
        try:
            quotes = self.provider.fetch_quotes(["SH000001", "SZ399001"])
        except MarketDataSourceError as exc:
            logger.warning("当日快照不可用，末点可能缺成交额：%s", exc)
            return {}
        return {q.code: q for q in quotes if q.amount is not None}

    def _assemble(
        self,
        repo: DailyOhlcvRepository,
        start: date,
        today: date,
        overlay_code: Optional[str],
        warnings: List[str],
        snapshot: Optional[Dict[str, object]] = None,
    ) -> List[TurnoverPoint]:
        """把两个市场的数据按日期对齐后相加，再挂上个股成交额。"""
        sh = {r.trade_date: r for r in repo.load_range("INDEX", "SH000001", start, today)}
        sz = {r.trade_date: r for r in repo.load_range("INDEX", "SZ399106", start, today)}
        overlay = {}
        if overlay_code:
            overlay = {
                r.trade_date: r
                for r in repo.load_range("STOCK", overlay_code, start, today)
            }

        snapshot = snapshot or {}
        # 取交集：只有一边有数据的日期是半天数据，宁可不出点也不出错的量
        points: List[TurnoverPoint] = []
        missing_amount = 0
        for day in sorted(set(sh) & set(sz)):
            amount = _sum_dec(sh[day].amount, sz[day].amount)
            volume = _sum_dec(sh[day].volume, sz[day].volume)

            # 末点一律以实时快照为准：同花顺当天那行常常是「量 0 / 额空」的占位，
            # 盘中还会持续变化，用快照覆盖比用半成品更准。
            if day == today.isoformat() and snapshot:
                sh_q = snapshot.get("SH000001")
                sz_q = snapshot.get("SZ399001")
                if sh_q is not None and sz_q is not None:
                    if amount is None:
                        amount = sh_q.amount + sz_q.amount  # type: ignore[attr-defined]
                    if volume is None or volume <= 0:
                        # 东财快照的成交量单位是手，×100 转股后再相加
                        volume = (
                            (sh_q.volume or Decimal(0)) * 100  # type: ignore[attr-defined]
                            + (sz_q.volume or Decimal(0)) * 100  # type: ignore[attr-defined]
                        )

            if amount is None:
                missing_amount += 1
            overlay_row = overlay.get(day)
            overlay_amount = _dec_text(overlay_row.amount) if overlay_row else None
            points.append(
                TurnoverPoint(
                    date=day,
                    amount=_to_float(amount / Decimal("100000000")) if amount is not None else None,
                    # 股 → 亿手：1 手 = 100 股
                    volume=_to_float(volume / Decimal("10000000000")) if volume is not None else None,
                    overlayAmount=(
                        _to_float(overlay_amount / Decimal("100000000"))
                        if overlay_amount is not None
                        else None
                    ),
                )
            )

        if not points:
            raise MarketDataSourceError("本地量能数据为空，无法作图")

        if missing_amount == len(points):
            warnings.append(
                "成交额历史暂缺（上游未提供），当前仅展示成交量；数据恢复后会自动补齐"
            )
        elif missing_amount:
            warnings.append(f"有 {missing_amount} 个交易日缺少成交额，图中该段留空")
        return points

    def _summary(self, quotes) -> MarketSummary:
        """按返回的指数做横向汇总（不是全市场涨跌家数，口径要说清楚）。

        ``totalAmount`` 是**沪深两市合计**，只取上证指数 + 深证成指两个市场代表：
        7 个指数全加会把深市（成指与综指口径相同）重复计算，得到的数字没有意义。
        """
        up = down = flat = 0
        leader = None
        laggard = None
        best: Optional[Decimal] = None
        worst: Optional[Decimal] = None

        for quote in quotes:
            direction = _direction(quote.change_pct)
            if direction == "up":
                up += 1
            elif direction == "down":
                down += 1
            else:
                flat += 1

            pct = quote.change_pct
            if pct is None:
                continue
            if best is None or pct > best:
                best, leader = pct, quote.code
            if worst is None or pct < worst:
                worst, laggard = pct, quote.code

        by_code = {q.code: q for q in quotes}
        sh_amount = by_code["SH000001"].amount if "SH000001" in by_code else None
        sz_amount = by_code["SZ399001"].amount if "SZ399001" in by_code else None
        total_text = "-"
        if sh_amount is not None and sz_amount is not None:
            total_text = _in_yi(sh_amount + sz_amount)

        return MarketSummary(
            upCount=up,
            downCount=down,
            flatCount=flat,
            totalAmount=total_text,
            leaderCode=leader,
            laggardCode=laggard,
        )
