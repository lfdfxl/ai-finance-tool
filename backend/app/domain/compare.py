"""基金对比计算引擎（纯函数，不碰 DB / HTTP）。

模块: domain.compare
作者: WorkBuddy
创建/更新时间: 2026-11-09

设计依据（2026-11-09 调研天天基金 / 支付宝 / 且慢的基金对比）:
    1. **必须归一化**：不同基金的单位净值量级完全不同（1.0 与 4.5），
       直接画在一起没有意义。各平台都把区间起点归一到 0%（或 100），
       展示「累计收益率」而非净值。本模块用 0% 起点。
    2. **共同可比区间**：几只基金成立时间不同时，取**最晚成立者**开始有净值的
       日期作为统一起点；只在所有基金都有净值的交易日上取点，避免前向填充
       造成「没数据的日子假装没跌」。
    3. 指标除收益外还要有风险：年化波动率、最大回撤、夏普比率、
       上涨交易日占比；天天基金 / 支付宝的「风险数据」板块就是这个口径。
    4. **相关性矩阵**（且慢资产配置工具的做法）：用日收益率算 Pearson 相关，
       帮用户发现「买了 3 只其实走势几乎一样的基金」，属于对比里比较秀的部分。
    5. 可叠加宽基基准（沪深300 / 中证500 / 创业板指），对应支付宝
       「业绩走势与沪深300对比」。

口径（必须在 UI 明示）:
    - 计价用**复权净值**（含红利再投资），未计申赎费与税费；
    - 夏普比率 = (年化收益率 - 无风险利率 1.5%) / 年化波动率；
    - 年化波动率 = 日收益率标准差 × sqrt(244)；
    - 年化收益率 = (期末/期初)^(365/自然日数) - 1；
    - 相关性只使用各基金**共同交易日**的日收益率；样本 < 30 日不计算。
    - 历史数据不构成投资建议，也不预测未来表现。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, getcontext
from typing import Dict, List, Optional, Sequence, Tuple

getcontext().prec = 28

TRADING_DAYS_PER_YEAR = Decimal("244")
RISK_FREE_RATE = Decimal("0.015")
MIN_CORRELATION_SAMPLES = 30

#: 阶段涨幅窗口（自然日）
STAGE_WINDOWS: Tuple[Tuple[str, int], ...] = (
    ("1m", 30), ("3m", 91), ("6m", 182), ("1y", 365), ("3y", 1095),
)


@dataclass(frozen=True)
class CompareFund:
    """一只待对比基金的复权净值序列。"""

    code: str
    name: str
    category: str
    points: List[Tuple[date, Decimal]]


@dataclass(frozen=True)
class CompareMetric:
    """一只基金的对比指标（百分数，除 sharpe / positiveDays）。"""

    code: str
    total_return: Decimal
    annualized: Optional[Decimal]
    max_drawdown: Decimal
    volatility: Optional[Decimal]
    sharpe: Optional[Decimal]
    positive_days: Optional[Decimal]
    stage: Dict[str, Optional[Decimal]]


@dataclass(frozen=True)
class CompareOutcome:
    """对比结果。"""

    start: date
    end: date
    common_days: List[date]
    series: Dict[str, List[Tuple[date, Decimal]]]
    metrics: List[CompareMetric]
    correlation: List[List[Optional[Decimal]]]
    warnings: List[str]


def _pct(value: Decimal) -> Decimal:
    return (value * Decimal(100)).quantize(Decimal("0.01"))


def _decimal_std(values: Sequence[Decimal]) -> Optional[Decimal]:
    if len(values) < 2:
        return None
    mean = sum(values, Decimal("0")) / Decimal(len(values))
    var = sum((v - mean) ** 2 for v in values) / Decimal(len(values) - 1)
    return var.sqrt()


def common_calendar(funds: Sequence[CompareFund], start: date, end: date) -> Tuple[date, List[date]]:
    """求共同可比起点与共同交易日。

    Returns:
        ``(统一起点, 共同交易日升序列表)``。起点取各基金在区间内首个净值日的
        最大值（最晚成立者），随后只保留所有基金都有净值的日期。
    """
    maps = [{d: v for d, v in f.points if start <= d <= end} for f in funds]
    if not maps or any(not m for m in maps):
        return start, []
    first = max(min(m) for m in maps)
    days = sorted(set.intersection(*[set(m) for m in maps]))
    days = [d for d in days if d >= first]
    return first, days


def _returns(values: Sequence[Decimal]) -> List[Decimal]:
    return [
        (values[i] - values[i - 1]) / values[i - 1]
        for i in range(1, len(values))
        if values[i - 1] > 0
    ]


def _max_drawdown(values: Sequence[Decimal]) -> Decimal:
    peak = Decimal("0")
    worst = Decimal("0")
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            worst = max(worst, (peak - v) / peak)
    return worst


def _stage_returns(
    days: Sequence[date], values: Sequence[Decimal]
) -> Dict[str, Optional[Decimal]]:
    """阶段涨幅：以区间末日为基准往前回溯各窗口，取不晚于目标日的最近净值。"""
    out: Dict[str, Optional[Decimal]] = {}
    if not days or not values:
        return {key: None for key, _ in STAGE_WINDOWS}
    last_day, last_value = days[-1], values[-1]
    for key, window in STAGE_WINDOWS:
        target = last_day - timedelta(days=window)
        idx = None
        for i, d in enumerate(days):
            if d <= target:
                idx = i
            else:
                break
        if idx is None or idx >= len(values) - 1 or values[idx] <= 0:
            out[key] = None
            continue
        out[key] = _pct((last_value - values[idx]) / values[idx])
    return out


def _pearson(a: Sequence[Decimal], b: Sequence[Decimal]) -> Optional[Decimal]:
    if len(a) != len(b) or len(a) < MIN_CORRELATION_SAMPLES:
        return None
    ma = sum(a, Decimal("0")) / Decimal(len(a))
    mb = sum(b, Decimal("0")) / Decimal(len(b))
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = sum((x - ma) ** 2 for x in a)
    db = sum((y - mb) ** 2 for y in b)
    if da <= 0 or db <= 0:
        return None
    return (cov / (da * db).sqrt()).quantize(Decimal("0.0001"))


def compare(
    funds: Sequence[CompareFund],
    benchmark: Optional[CompareFund],
    start: date,
    end: date,
) -> CompareOutcome:
    """执行多基金对比计算。

    Args:
        funds: 2~4 只基金的复权净值全序列。
        benchmark: 可选宽基基准（同样归一化处理）；None 表示不叠加。
        start: 用户选择的区间起点。
        end: 用户选择的区间终点。

    Returns:
        ``CompareOutcome``；series 的 key 是基金代码（基准用 ``__benchmark__``），
        value 是 ``(日期, 累计收益率%)``。
    """
    warnings: List[str] = []
    first, days = common_calendar(funds, start, end)
    if len(days) < 2:
        return CompareOutcome(start, end, [], {}, [], [], ["所选区间内没有足够的共同交易日"])

    if first > start + timedelta(days=30):
        warnings.append(
            f"共同可比起点为 {first.isoformat()}（取最晚成立基金的净值起始日），"
            "更早的基金历史已按同一口径截断，保证公平"
        )
    if len(days) < 60:
        warnings.append(f"共同交易日仅 {len(days)} 天，风险指标与相关性可能不稳定")

    series: Dict[str, List[Tuple[date, Decimal]]] = {}
    aligned_values: Dict[str, List[Decimal]] = {}
    metrics: List[CompareMetric] = []

    for fund in funds:
        m = {d: v for d, v in fund.points}
        values = [m[d] for d in days]
        base = values[0]
        if base <= 0:
            warnings.append(f"{fund.code} 起始净值异常，已跳过")
            continue
        aligned_values[fund.code] = values
        series[fund.code] = [
            (d, _pct((v - base) / base)) for d, v in zip(days, values)
        ]
        rets = _returns(values)
        total = (values[-1] - base) / base
        span_days = max(1, (days[-1] - days[0]).days)
        annual: Optional[Decimal] = None
        if values[-1] > 0 and base > 0 and span_days >= 30:
            ratio = float(values[-1] / base)
            annual = (
                Decimal(str(ratio ** (365.0 / span_days) - 1.0)) * Decimal(100)
            ).quantize(Decimal("0.01"))
        std = _decimal_std(rets)
        vol = (std * TRADING_DAYS_PER_YEAR.sqrt() * Decimal(100)).quantize(Decimal("0.01")) if std else None
        sharpe = (
            ((annual / Decimal(100) - RISK_FREE_RATE) / (vol / Decimal(100))).quantize(Decimal("0.001"))
            if annual is not None and vol and vol > 0 else None
        )
        positive = (
            (Decimal(sum(1 for r in rets if r > 0)) / Decimal(len(rets)) * Decimal(100)).quantize(Decimal("0.01"))
            if rets else None
        )
        metrics.append(
            CompareMetric(
                code=fund.code,
                total_return=_pct(total),
                annualized=annual,
                max_drawdown=_pct(_max_drawdown(values)),
                volatility=vol,
                sharpe=sharpe,
                positive_days=positive,
                stage=_stage_returns(days, values),
            )
        )

    if benchmark is not None:
        bm = {d: v for d, v in benchmark.points}
        common_bm = [bm[d] for d in days if d in bm]
        if len(common_bm) >= 2:
            bdays = [d for d in days if d in bm]
            bbase = common_bm[0]
            if bbase > 0:
                series["__benchmark__"] = [
                    (d, _pct((bm[d] - bbase) / bbase)) for d in bdays
                ]
        else:
            warnings.append("基准指数在共同区间内无足够数据，已不叠加")

    codes = [m.code for m in metrics]
    corr: List[List[Optional[Decimal]]] = []
    for a in codes:
        row: List[Optional[Decimal]] = []
        for b in codes:
            if a == b:
                row.append(Decimal("1.0000"))
            else:
                row.append(_pearson(_returns(aligned_values[a]), _returns(aligned_values[b])))
        corr.append(row)

    return CompareOutcome(first, days[-1], days, series, metrics, corr, warnings)
