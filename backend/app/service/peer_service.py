"""同业对比服务。

用途: 把「多只股票 + 各自所属行业」编排成一张可直接渲染的对比表：
      逐股指标、行业基准（中位数/均值）、个股在同业中的排名与分位。
模块: service.peer_service
作者: WorkBuddy
创建/更新时间: 2026-10-27
依赖: app.datasource.peer, app.dto.peer

数据来源与口径（详见 ``datasource/peer.py`` 顶部说明）:
    - 行情/估值/市值 ← 腾讯 ``qt.gtimg.cn``（与东财 push2 实测逐项一致）；
    - 财报指标 ← 东财 F10 ``RPT_F10_FINANCE_MAINFINADATA``（**最新报告期**，非 TTM）；
    - 行业归属与成分 ← 东财 F10 ``RPT_F10_CORETHEME_BOARDTYPE``。

行业基准怎么算:
    完全由**成分股实时快照**自行聚合，不采信上游给的"行业平均"。
    原因：东财个股页的行业平均用的是算术平均，遇到亏损股会把净利率拉到
    280% 这种失真值（2026-10-27 实测 300059 页面）。这里同时给中位数与均值，
    中位数作为主口径。
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.datasource.base import ProviderUnavailableError
from app.datasource.peer import (
    FinancialReport,
    IndustryMembership,
    PeerDataProvider,
    Quote,
    TTLCache,
)
from app.domain.enums import DISCLAIMER
from app.dto.peer import (
    MAX_PEERS,
    METRIC_SPECS,
    MIN_PEERS,
    RANKED_KEYS,
    IndustryBenchmark,
    IndustryBrief,
    MetricRank,
    PeerCompareData,
    PeerCompareQuery,
    PeerStock,
    MetricSpec,
)
from app.errors import DataSourceUnavailableError, InvalidParamError
from app.repository.market_cache_repo import MarketCacheRepository

logger = logging.getLogger(__name__)

#: 金额类指标（内部以「元」保存，下发转「亿元」）
_MONEY_KEYS = frozenset({"amount", "totalMarketCap", "floatMarketCap"})

#: 估值类指标：<= 0 视为无效（亏损或资不抵债），不参与行业聚合与排名
_POSITIVE_KEYS = frozenset({"peTtm", "peDynamic", "pb"})

#: 行业基准覆盖率低于该比例时提示（可能盘中停牌/退市导致）
_COVERAGE_WARN = 0.6

#: 缓存 TTL（秒）：盘中 60 秒足够新，又能挡住重复点击
_CACHE_TTL = 60.0

#: 数据库二级缓存的键前缀。复用 market_cache 表，不另建表：
#: 这张表本来就是「市场级 / 慢变数据的通用 JSON 缓存」。
_DB_CACHE_PREFIX = "peer-compare:"

#: 数据库缓存 TTL（小时）：5 分钟。跨进程共享、重启后仍可命中，
#: 用于挡住同一组合的重复查询，减少对上游行情/F10 的请求次数。
_DB_CACHE_TTL_HOURS = 5.0 / 60.0

_CODE_PREFIX_RE = re.compile(r"^(?:sh|sz|bj|SH|SZ|BJ)", re.IGNORECASE)


def normalize_codes(raw: str) -> List[str]:
    """把用户输入的代码串归一化为 6 位代码列表（保序去重）。

    支持 ``600519`` / ``sh600519`` / ``600519.SH`` / 逗号或空格分隔。

    Args:
        raw: 原始代码串。

    Returns:
        6 位 A 股代码列表。

    Raises:
        InvalidParamError: 出现非法代码。
    """
    parts = [p for p in re.split(r"[,\s]+", raw.strip()) if p]
    out: List[str] = []
    for part in parts:
        token = _CODE_PREFIX_RE.sub("", part.strip()).split(".")[0]
        if len(token) != 6 or not token.isdigit():
            raise InvalidParamError(f"代码「{part}」不合法：A 股代码应为 6 位数字")
        if token not in out:
            out.append(token)
    if not out:
        # 全空白/全分隔符：这里显式拒绝，避免下游拿到空列表后报出更难懂的错
        raise InvalidParamError("请至少提供一只股票代码")
    return out


def _fmt(value: Optional[Decimal], divisor: Optional[Decimal] = None) -> Optional[str]:
    """把 Decimal 格式化为两位小数字符串（缺失返回 None）。"""
    if value is None:
        return None
    scaled = value if divisor is None else value / divisor
    try:
        return str(scaled.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except Exception:  # noqa: BLE001 - 极端数值（Inf/过大）直接放弃展示
        return None


def _median(values: Sequence[Decimal]) -> Optional[Decimal]:
    """中位数；空序列返回 None。"""
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / Decimal(2)


def _mean(values: Sequence[Decimal]) -> Optional[Decimal]:
    """算术均值；空序列返回 None。"""
    if not values:
        return None
    return sum(values, Decimal(0)) / Decimal(len(values))


class PeerService:
    """同业对比业务逻辑。

    Args:
        provider: 同业对比数据源。
        today: 可注入的"今天"（测试用，默认取系统日期）。
    """

    def __init__(self, provider: PeerDataProvider, today: Optional[date] = None) -> None:
        self.provider = provider
        self._today = today or date.today()
        self._cache = TTLCache(ttl=_CACHE_TTL, max_size=64)

    # ------------------------------------------------------------------ 入口

    def compare(
        self, query: PeerCompareQuery, session: Optional[Session] = None
    ) -> PeerCompareData:
        """执行同业对比。

        Args:
            query: 已校验的查询参数。
            session: 数据库会话；传入时启用 market_cache 二级缓存。

        Returns:
            对比结果。

        Raises:
            InvalidParamError: 标的数量不在 2..6。
            DataSourceUnavailableError: 行情源完全不可用。
        """
        codes = normalize_codes(query.codes)
        if len(codes) < MIN_PEERS:
            raise InvalidParamError(f"至少选择 {MIN_PEERS} 只股票才能对比")
        if len(codes) > MAX_PEERS:
            raise InvalidParamError(f"一次最多对比 {MAX_PEERS} 只股票")

        key = tuple(codes)
        cached = self._cache.get(key)
        if cached is not None:
            return cached.model_copy(update={"fromCache": True})

        # 二级缓存落库：market_cache（跨进程共享、重启后仍可命中）
        cache_key = _DB_CACHE_PREFIX + ",".join(codes)
        if session is not None:
            raw = MarketCacheRepository(session).get(cache_key, _DB_CACHE_TTL_HOURS)
            if isinstance(raw, dict):
                try:
                    data = PeerCompareData.model_validate(raw)
                except ValueError:
                    logger.warning("同业对比缓存反序列化失败，忽略该缓存")
                else:
                    self._cache.set(key, data)
                    return data.model_copy(update={"fromCache": True})

        data = self._build(codes)
        self._cache.set(key, data)
        if session is not None:
            try:
                MarketCacheRepository(session).put(cache_key, data.model_dump())
            except Exception:  # noqa: BLE001 - 缓存写失败不影响主流程
                logger.warning("同业对比结果写缓存失败", exc_info=True)
        return data

    # ------------------------------------------------------------------ 内部

    def _build(self, codes: List[str]) -> PeerCompareData:
        """组装对比数据。"""
        warnings: List[str] = []

        # ① 目标标的实时行情（腾讯批量，1 次请求）
        try:
            quotes = self.provider.fetch_quotes(codes)
        except ProviderUnavailableError as exc:
            raise DataSourceUnavailableError(
                "实时行情暂时不可用，请稍后重试", detail=str(exc)
            ) from exc

        # ② 行业归属（东财 F10 批量）
        industries: Dict[str, IndustryMembership] = {}
        try:
            industries = self.provider.fetch_industries(codes)
        except ProviderUnavailableError as exc:
            warnings.append("行业归属取数失败，本次不提供行业基准与同业排名")
            logger.warning("行业归属取数失败: %s", exc)

        # ③ 行业成分与成分股行情
        board_ids = list(dict.fromkeys(
            m.board_code for m in industries.values() if m.board_code
        ))
        members_by_board: Dict[str, List[str]] = {}
        if board_ids:
            with ThreadPoolExecutor(max_workers=min(4, len(board_ids))) as pool:
                futures = {
                    board: pool.submit(self._safe_board_members, board)
                    for board in board_ids
                }
                for board, future in futures.items():
                    members = future.result()
                    if members:
                        members_by_board[board] = members
                    else:
                        warnings.append(f"行业板块 {board} 的成分股取数失败，该行业无基准")
        else:
            members_by_board = {}

        all_member_codes = list(dict.fromkeys(
            code for codes_ in members_by_board.values() for code in codes_
        ))
        member_quotes: Dict[str, Quote] = {}
        if all_member_codes:
            try:
                member_quotes = self.provider.fetch_quotes(all_member_codes)
            except ProviderUnavailableError as exc:
                warnings.append("行业成分股行情取数失败，行业基准可能不完整")
                logger.warning("成分股行情取数失败: %s", exc)

        # ④ 财报：目标标的 + 行业成分（各一次批量请求）
        target_fin: Dict[str, FinancialReport] = {}
        try:
            target_fin = self.provider.fetch_financials_bulk(codes)
        except ProviderUnavailableError as exc:
            warnings.append("财报数据取数失败，财务类指标将为空")
            logger.warning("目标标的财报取数失败: %s", exc)
        peer_fin: Dict[str, FinancialReport] = {}
        if all_member_codes:
            try:
                peer_fin = self.provider.fetch_financials_bulk(all_member_codes)
            except ProviderUnavailableError as exc:
                warnings.append("行业成分股财报取数失败，财务类行业基准不可用")
                logger.warning("成分股财报取数失败: %s", exc)

        # ⑤ 行业基准
        benchmarks: List[IndustryBenchmark] = []
        benchmark_by_board: Dict[str, IndustryBenchmark] = {}
        for board in board_ids:
            members = members_by_board.get(board) or []
            membership = next(
                (m for m in industries.values() if m.board_code == board), None
            )
            if membership is None or not members:
                continue
            # 目标标的若不在成分表里（例如板块表尚未更新），补进来
            universe = list(dict.fromkeys(members + [
                c for c in codes
                if c in industries and industries[c].board_code == board
            ]))
            raw = {
                code: self._raw_metrics(
                    code, member_quotes.get(code), peer_fin.get(code)
                )
                for code in universe
            }
            medians: Dict[str, Optional[str]] = {}
            means: Dict[str, Optional[str]] = {}
            for spec in METRIC_SPECS:
                if not spec.aggregatable:
                    continue
                values = self._collect(raw, spec.key, universe)
                medians[spec.key] = _fmt(
                    _median(values), Decimal("100000000") if spec.key in _MONEY_KEYS else None
                )
                means[spec.key] = _fmt(
                    _mean(values), Decimal("100000000") if spec.key in _MONEY_KEYS else None
                )
            benchmark = IndustryBenchmark(
                boardCode=board,
                name=membership.board_name,
                parentName=membership.parent_name,
                peerCount=len(members),
                sampled=sum(1 for c in universe if c in member_quotes),
                medians=medians,
                means=means,
                members=universe,
            )
            benchmarks.append(benchmark)
            benchmark_by_board[board] = benchmark
            if benchmark.sampled < benchmark.peerCount * _COVERAGE_WARN:
                warnings.append(
                    f"行业「{membership.board_name}」{benchmark.peerCount} 只成分股中"
                    f"仅取到 {benchmark.sampled} 只行情，基准可能不完整"
                )
            if benchmark.peerCount < 5:
                warnings.append(
                    f"行业「{membership.board_name}」仅 {benchmark.peerCount} 只成分股，"
                    "中位数参考意义有限"
                )

        # ⑥ 逐股组装
        stocks: List[PeerStock] = []
        report_periods: List[str] = []
        for code in codes:
            quote = quotes.get(code)
            fin = target_fin.get(code)
            membership = industries.get(code)
            stock_warnings: List[str] = []
            if quote is None:
                stock_warnings.append("未取到实时行情")
            if fin is None:
                stock_warnings.append("未取到财报数据")
            if membership is None:
                stock_warnings.append("未识别所属行业")

            raw = self._raw_metrics(code, quote, fin)
            metrics = {
                spec.key: _fmt(
                    raw.get(spec.key),
                    Decimal("100000000") if spec.key in _MONEY_KEYS else None,
                )
                for spec in METRIC_SPECS
            }

            ranks: Dict[str, MetricRank] = {}
            benchmark = (
                benchmark_by_board.get(membership.board_code) if membership else None
            )
            if benchmark is not None:
                universe = benchmark.members
                peer_raw = {
                    c: self._raw_metrics(
                        c, member_quotes.get(c), peer_fin.get(c)
                    )
                    for c in universe
                }
                for spec in METRIC_SPECS:
                    if spec.key not in RANKED_KEYS:
                        continue
                    rank = self._rank(
                        raw.get(spec.key),
                        self._collect(peer_raw, spec.key, universe),
                        spec.direction,
                    )
                    if rank is not None:
                        ranks[spec.key] = rank

            period = fin.report_name if fin else None
            if period and period not in report_periods:
                report_periods.append(period)

            stocks.append(
                PeerStock(
                    code=code,
                    name=(quote.name if quote else (fin.code if fin else code)),
                    industry=(
                        IndustryBrief(
                            boardCode=membership.board_code,
                            name=membership.board_name,
                            parentName=membership.parent_name,
                            level=membership.level,
                        )
                        if membership
                        else None
                    ),
                    reportPeriod=period,
                    quoteTime=quote.quote_time if quote else "",
                    metrics=metrics,
                    ranks=ranks,
                    sources={
                        "quote": "tencent:qt.gtimg.cn",
                        "financials": fin.source if fin else "",
                        "industry": membership.source if membership else "",
                    },
                    warnings=stock_warnings,
                )
            )

        primary = industries.get(codes[0])
        logger.info(
            "同业对比完成 codes=%s industries=%s benchmarks=%s warnings=%d",
            ",".join(codes),
            [b.name for b in benchmarks],
            {b.boardCode: b.sampled for b in benchmarks},
            len(warnings),
        )

        return PeerCompareData(
            asOf=self._today.isoformat(),
            metrics=list(METRIC_SPECS),
            stocks=stocks,
            industries=benchmarks,
            primaryIndustryCode=primary.board_code if primary else None,
            warnings=warnings,
            sources={
                "quote": "tencent:qt.gtimg.cn",
                "financials": "eastmoney:RPT_F10_FINANCE_MAINFINADATA",
                "industry": "eastmoney:RPT_F10_CORETHEME_BOARDTYPE",
                "fetchedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            disclaimer=DISCLAIMER,
        )

    # ------------------------------------------------------------------ 工具

    def _safe_board_members(self, board: str) -> List[str]:
        """取板块成分股代码；失败时返回空列表（由调用方记告警）。"""
        try:
            return [m.code for m in self.provider.fetch_board_members(board)]
        except ProviderUnavailableError as exc:
            logger.warning("板块成分取数失败 board=%s err=%s", board, exc)
            return []

    @staticmethod
    def _raw_metrics(
        code: str,
        quote: Optional[Quote],
        fin: Optional[FinancialReport],
    ) -> Dict[str, Optional[Decimal]]:
        """把一只股票的行情与财报拼成「指标键 -> Decimal」。

        单位保持内部口径（金额为元、比例为百分数），格式化在下发前统一做。
        """
        position: Optional[Decimal] = None
        if (
            quote is not None
            and quote.price is not None
            and quote.high_52w is not None
            and quote.low_52w is not None
            and quote.high_52w > quote.low_52w
        ):
            span = quote.high_52w - quote.low_52w
            position = (quote.price - quote.low_52w) / span * Decimal(100)

        def q(attr: str) -> Optional[Decimal]:
            return getattr(quote, attr) if quote is not None else None

        def f(attr: str) -> Optional[Decimal]:
            return getattr(fin, attr) if fin is not None else None

        return {
            "price": q("price"),
            "changePct": q("change_pct"),
            "amount": q("amount"),
            "turnoverRate": q("turnover_rate"),
            "volumeRatio": q("volume_ratio"),
            "positionIn52w": position,
            "totalMarketCap": q("total_mcap"),
            "floatMarketCap": q("float_mcap"),
            "peTtm": q("pe_ttm"),
            "peDynamic": q("pe_dynamic"),
            "pb": q("pb"),
            "roe": f("roe"),
            "grossMargin": f("gross_margin"),
            "netMargin": f("net_margin"),
            "revenueGrowth": f("revenue_growth"),
            "profitGrowth": f("profit_growth"),
            "debtRatio": f("debt_ratio"),
        }

    @staticmethod
    def _collect(
        raw: Dict[str, Dict[str, Optional[Decimal]]],
        key: str,
        universe: Iterable[str],
    ) -> List[Decimal]:
        """收集某指标在给定股票集合里的**有效**取值。

        估值类（PE/PB）剔除 ``<= 0``：亏损股的 PE 为负，
        混入中位数会把行业估值拉低到无意义的水平。
        """
        values: List[Decimal] = []
        for code in universe:
            value = raw.get(code, {}).get(key)
            if value is None:
                continue
            if key in _POSITIVE_KEYS and value <= 0:
                continue
            values.append(value)
        return values

    @staticmethod
    def _rank(
        value: Optional[Decimal],
        peers: Sequence[Decimal],
        direction: str,
    ) -> Optional[MetricRank]:
        """计算某指标在同行中的名次与分位。

        Args:
            value: 该股取值。
            peers: 同业取值（含该股自身）。
            direction: ``asc`` 越小越优 / ``desc`` 越大越优。

        Returns:
            ``MetricRank``；样本不足或取值缺失时返回 None。
        """
        if value is None or direction == "none" or len(peers) < 2:
            return None
        if direction == "asc":
            better = sum(1 for v in peers if v < value)
        else:
            better = sum(1 for v in peers if v > value)
        lower = sum(1 for v in peers if v < value)
        total = len(peers)
        percentile = Decimal(lower) / Decimal(total - 1) * Decimal(100)
        return MetricRank(
            rank=better + 1,
            total=total,
            percentile=_fmt(percentile) or "0.00",
        )
