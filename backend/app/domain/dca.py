"""模拟定投回测引擎（纯函数，不碰 DB / HTTP）。

模块: domain.dca
作者: WorkBuddy
创建/更新时间: 2026-11-08

周期规则（参照支付宝《基金定投协议》render.alipay.com）:
    - 扣款日遇非交易日**顺延至下一个交易日**，按顺延当日净值确认份额；
    - 「若遇到顺延后的扣款日与下一个扣款日重合，则仅扣一次款」→ 排期必须去重；
    - 设置计划当日不扣款 → 计划日必须严格晚于起始日；
    - 每周/每两周指定周几，每月指定几号（限 1~28，避免 2 月无 29/30/31）。

慧定投扣款率（按公开资料还原，非支付宝当前官方口径）:
    T 日用 **T-1 日**三个量：指数收盘价、指数 N 日均线、近 10 日振幅。
    高于均线：偏离越大扣得越少（90% / 80% / 70% / 60%）。
    低于均线且近 10 日振幅 ≤5%：越跌买得越多（180%~210%）。
    低于均线但近 10 日振幅 >5%：判定为快速下跌初期，先观望（60%~110%）。
    官方宣传的扣款率区间是 60%~210%，故低波动档的上限截断在 210%
    （部分二手资料写 230%，此处从保守口径）。
    参考指数沪深300 / 中证500 / 创业板指，均线 180 / 250 / 500 日。

    本模块另支持用**基金自身复权净值**替代指数做同一套均线判断
    （用户要求的「基金高于/低于均线」），以及 ``intensity`` 缩放档位幅度
    （对应支付宝「级差」：稳健 0.5 / 标准 1.0 / 激进 1.5）。

回测口径（必须在 UI 明示）:
    - 计价序列用**复权净值**（含红利再投资，忽略申赎费、税费、滑点）；
    - 每期买入份额 = 当期金额 / 当日复权净值，期末市值 = 总份额 × 期末复权净值；
    - T 日扣款按 T 日净值，智能策略的信号取 T-1；
    - 年化用 XIRR（不规则现金流内部收益率），不是「总收益 / 总投入」；
    - 历史回测不构成对未来收益的承诺，换区间结论常反转。
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

#: 定投频率
FREQ_DAILY = "DAILY"
FREQ_WEEKLY = "WEEKLY"
FREQ_BIWEEKLY = "BIWEEKLY"
FREQ_MONTHLY = "MONTHLY"
#: 期初一次性买入（作为定投的机会成本对照，不是定投频率，但复用同一套回测口径）
FREQ_LUMP_SUM = "LUMP_SUM"
FREQUENCIES = (FREQ_DAILY, FREQ_WEEKLY, FREQ_BIWEEKLY, FREQ_MONTHLY, FREQ_LUMP_SUM)

#: 策略
STRATEGY_FIXED = "FIXED"
STRATEGY_MA_INDEX = "MA_INDEX"
STRATEGY_MA_NAV = "MA_NAV"
#: 回撤加仓：相对自身历史高点的回撤越深买得越多，不假设均值回归
STRATEGY_DRAWDOWN = "DRAWDOWN"
STRATEGIES = (STRATEGY_FIXED, STRATEGY_MA_INDEX, STRATEGY_MA_NAV, STRATEGY_DRAWDOWN)

#: 分红处理
DIV_REINVEST = "REINVEST"
DIV_CASH = "CASH"
DIVIDEND_MODES = (DIV_REINVEST, DIV_CASH)

#: 均线窗口
MA_WINDOWS = (180, 250, 500)

#: 慧定投高于均线的偏离档位（上界, 扣款率）
_ABOVE_BANDS = (
    (Decimal("0.15"), Decimal("0.90")),
    (Decimal("0.50"), Decimal("0.80")),
    (Decimal("1.00"), Decimal("0.70")),
)
#: 低于均线、低波动（近 10 日振幅 <=5%）的档位
_BELOW_CALM = (
    (Decimal("0.05"), Decimal("1.80")),
    (Decimal("0.10"), Decimal("1.90")),
    (Decimal("0.20"), Decimal("2.00")),
    (Decimal("0.30"), Decimal("2.10")),
    (Decimal("0.40"), Decimal("2.10")),
)
#: 低于均线、高波动（近 10 日振幅 >5%）的档位：先观望
_BELOW_VOLATILE = (
    (Decimal("0.05"), Decimal("0.60")),
    (Decimal("0.10"), Decimal("0.70")),
    (Decimal("0.20"), Decimal("0.80")),
    (Decimal("0.30"), Decimal("0.90")),
    (Decimal("0.40"), Decimal("1.00")),
)

_RATE_MIN = Decimal("0.50")
_RATE_MAX = Decimal("2.10")
_AMPLITUDE_THRESHOLD = Decimal("0.05")


@dataclass(frozen=True)
class DcaPlan:
    """一个待回测的定投方案。

    Attributes:
        id: 前端生成的稳定标识，用于对比表引用。
        label: 展示名，如「每周三 · 慧定投(沪深300/250日)」。
        frequency: DAILY / WEEKLY / BIWEEKLY / MONTHLY。
        strategy: FIXED / MA_INDEX / MA_NAV。
        base_amount: 每期基础金额（元）。
        weekday: 周几，0=周一 ... 4=周五（WEEKLY / BIWEEKLY 用）。
        day_of_month: 每月几号，1~28（MONTHLY 用）。
        index_code: HS300 / CSI500 / GEM（MA_INDEX 用）。
        ma_window: 均线窗口，180 / 250 / 500。
        intensity: 档位强度，0.5 稳健 / 1.0 标准 / 1.5 激进。
        dividend_mode: REINVEST 红利再投资（复权净值口径） /
            CASH 现金分红（按单位净值买入，分红以现金取出，期末加回）。
    """

    id: str
    label: str
    frequency: str
    strategy: str
    base_amount: Decimal
    weekday: int = 0
    day_of_month: int = 1
    index_code: str = "HS300"
    ma_window: int = 250
    intensity: Decimal = Decimal("1.0")
    dividend_mode: str = DIV_REINVEST


@dataclass(frozen=True)
class NavPoint:
    """计价序列上的一个点。

    Attributes:
        day: 净值日。
        value: 复权净值（红利再投资口径的计价序列）。
        unit: 单位净值（现金分红口径按它买入）。
        dividend: 当日每份现金分红（元），来自 F10 分红送配事件。
        split_ratio: 当日份额折算/分拆比例（1 份折算为多少份），非事件日为 1。
    """

    day: date
    value: Decimal
    unit: Optional[Decimal] = None
    dividend: Optional[Decimal] = None
    split_ratio: Decimal = Decimal("1")


@dataclass(frozen=True)
class IndexPoint:
    """参考指数日线。"""

    day: date
    close: Decimal


@dataclass
class DcaResult:
    """单个方案的回测结果。所有金额/比率以字符串下发前由 DTO 转换。"""

    plan_id: str
    label: str
    frequency: str
    strategy: str
    invested: Decimal = Decimal("0")
    final_value: Decimal = Decimal("0")
    profit: Decimal = Decimal("0")
    return_rate: Decimal = Decimal("0")
    annualized: Optional[Decimal] = None
    max_drawdown: Decimal = Decimal("0")
    contributions: int = 0
    avg_amount: Decimal = Decimal("0")
    min_amount: Decimal = Decimal("0")
    max_amount: Decimal = Decimal("0")
    dividend_cash: Decimal = Decimal("0")
    curve: List[Tuple[date, Decimal, Decimal]] = field(default_factory=list)
    contribution_flows: List[Tuple[date, Decimal]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _as_day(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise TypeError(f"无法识别的日期类型：{type(value)!r}")


def generate_schedule(
    trade_days: Sequence[date],
    start: date,
    end: date,
    frequency: str,
    weekday: int = 0,
    day_of_month: int = 1,
) -> List[date]:
    """生成实际扣款日（已顺延、已去重、已按交易日过滤）。

    Args:
        trade_days: 基金净值日期升序序列。
        start: 回测起点（不含，协议规定设置当日不扣款）。
        end: 回测终点（含）。
        frequency: 频率。
        weekday: 0=周一 ... 4=周五。
        day_of_month: 1~28。

    Returns:
        实际扣款日列表（升序、无重复）。
    """
    days = sorted(set(_as_day(d) for d in trade_days))
    if not days or start >= end:
        return []

    planned: List[date] = []
    if frequency == FREQ_DAILY:
        planned = [d for d in days if start < d <= end]
    elif frequency in (FREQ_WEEKLY, FREQ_BIWEEKLY):
        step = 7 if frequency == FREQ_WEEKLY else 14
        # 找 start 之后第一个目标周几
        cursor = start + timedelta(days=1)
        cursor += timedelta(days=(weekday - cursor.weekday()) % 7)
        while cursor <= end:
            planned.append(cursor)
            cursor += timedelta(days=step)
    elif frequency == FREQ_LUMP_SUM:
        # 期初一次性买入：起始日之后第一个交易日，全区间只扣一次。
        # 前端会把 baseAmount 设为「年度预算 × 区间年数」，让总投入与定投方案可比。
        idx = bisect_right(days, start)
        if idx < len(days) and days[idx] <= end:
            planned = [days[idx]]
    elif frequency == FREQ_MONTHLY:
        dom = max(1, min(28, int(day_of_month)))
        year, month = start.year, start.month
        while True:
            try:
                candidate = date(year, month, dom)
            except ValueError:
                candidate = None
            if candidate is not None and start < candidate <= end:
                planned.append(candidate)
            # 推进到下一个月；超过 end 所在月即停止
            if (year, month) >= (end.year, end.month):
                break
            month += 1
            if month > 12:
                month, year = 1, year + 1
    else:
        raise ValueError(f"不支持的定投频率：{frequency!r}")

    # 顺延到 >= 计划日的第一个交易日；顺延后与下一期重合时只扣一次。
    result: List[date] = []
    used: set = set()
    for day in planned:
        idx = bisect_left(days, day)
        if idx >= len(days):
            continue
        actual = days[idx]
        if actual > end or actual in used:
            continue
        used.add(actual)
        result.append(actual)
    return result


def moving_average(values: Sequence[Decimal], idx: int, window: int) -> Optional[Decimal]:
    """取 ``values[idx]`` 处（含）往前 window 个点的均值；样本不足返回 None。"""
    if idx + 1 < window or window <= 0:
        return None
    chunk = values[idx + 1 - window : idx + 1]
    if any(v is None or v <= 0 for v in chunk):
        return None
    return sum(chunk, Decimal("0")) / Decimal(window)


def amplitude(values: Sequence[Decimal], idx: int, window: int = 10) -> Optional[Decimal]:
    """近 window 日振幅 = (区间最高 - 区间最低) / 区间最低；样本不足返回 None。"""
    if idx + 1 < window:
        return None
    chunk = values[idx + 1 - window : idx + 1]
    low = min(chunk)
    if low <= 0:
        return None
    return (max(chunk) - low) / low


def deduction_rate(
    price: Decimal,
    ma: Optional[Decimal],
    amp: Optional[Decimal],
    intensity: Decimal = Decimal("1.0"),
) -> Tuple[Decimal, str]:
    """慧定投式当期扣款率。

    Args:
        price: T-1 日参考价（指数收盘或基金复权净值）。
        ma: T-1 日 N 日均线；样本不足时返回 100%。
        amp: T-1 日近 10 日振幅；None 时按低波动处理。
        intensity: 档位强度，对「相对 100% 的偏移量」做缩放并 clamp 到 [50%, 210%]。

    Returns:
        ``(扣款率, 判定说明)``。
    """
    if ma is None or ma <= 0 or price <= 0:
        return Decimal("1.00"), "均线样本不足，按基础金额扣款"
    deviation = (price - ma) / ma

    if deviation >= 0:
        base = Decimal("0.60")
        for upper, rate in _ABOVE_BANDS:
            if deviation <= upper:
                base = rate
                break
        reason = f"高于均线 {deviation * 100:.1f}%，减额"
    else:
        down = -deviation
        high_vol = amp is not None and amp > _AMPLITUDE_THRESHOLD
        table = _BELOW_VOLATILE if high_vol else _BELOW_CALM
        base = Decimal("1.10") if high_vol else Decimal("2.10")
        for upper, rate in table:
            if down <= upper:
                base = rate
                break
        reason = (
            f"低于均线 {down * 100:.1f}% 且近 10 日振幅 "
            f"{(amp or Decimal('0')) * 100:.1f}%"
            + ("（波动过大，先观望）" if high_vol else "（低位加仓）")
        )

    adjusted = Decimal("1.00") + (base - Decimal("1.00")) * intensity
    adjusted = max(_RATE_MIN, min(_RATE_MAX, adjusted))
    return adjusted.quantize(Decimal("0.0001")), reason


def xirr(cashflows: Sequence[Tuple[date, Decimal]]) -> Optional[Decimal]:
    """不规则现金流内部收益率（年化，百分数）。

    Args:
        cashflows: ``(日期, 金额)``，投入为负、期末市值为正。

    Returns:
        年化收益率百分数（如 ``8.35`` 表示 8.35%）；无解时返回 None。
    """
    if len(cashflows) < 2:
        return None
    d0 = cashflows[0][0]
    flows = [(float((d - d0).days) / 365.0, float(amount)) for d, amount in cashflows]

    def npv(rate: float) -> float:
        try:
            return sum(amount / ((1.0 + rate) ** years) for years, amount in flows)
        except (ZeroDivisionError, OverflowError):
            return float("inf")

    lo, hi = -0.9999, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        value = npv(mid)
        if abs(value) < 1e-9:
            lo = hi = mid
            break
        if f_lo * value <= 0:
            hi, f_hi = mid, value
        else:
            lo, f_lo = mid, value
    rate = (lo + hi) / 2.0
    if rate <= -0.9999 or rate > 10:
        return None
    return (Decimal(str(rate)) * Decimal(100)).quantize(Decimal("0.01"))


_DRAWDOWN_BANDS = (
    (Decimal("0.05"), Decimal("1.00")),
    (Decimal("0.10"), Decimal("1.30")),
    (Decimal("0.20"), Decimal("1.60")),
    (Decimal("0.30"), Decimal("1.90")),
)


def deduction_rate_drawdown(
    price: Decimal,
    peak: Optional[Decimal],
    intensity: Decimal = Decimal("1.0"),
) -> Tuple[Decimal, str]:
    """回撤加仓：按「相对自身历史高点的回撤」决定扣款率。

    与慧定投的均线偏离不同，它**不假设均值回归**，因此更适合长期波动上行、
    却仍有阶段性回撤的资产（红利低波一类）。创新高时按基础金额正常投，
    回撤越深逐步加码，上限 210%。

    Args:
        price: T-1 日净值。
        peak: 截至 T-1 日的历史最高净值；None 时按基础金额。
        intensity: 档位强度。

    Returns:
        ``(扣款率, 判定说明)``。
    """
    if peak is None or peak <= 0 or price <= 0:
        return Decimal("1.00"), "历史高点样本不足，按基础金额扣款"
    if price >= peak:
        return Decimal("1.00"), "净值创新高，按基础金额扣款"
    drawdown = (peak - price) / peak
    base = Decimal("2.10")
    for upper, rate in _DRAWDOWN_BANDS:
        # 严格小于：恰好回撤 5% 就算进入第一档加仓，边界不落在「不动作」上
        if drawdown < upper:
            base = rate
            break
    adjusted = Decimal("1.00") + (base - Decimal("1.00")) * intensity
    adjusted = max(_RATE_MIN, min(_RATE_MAX, adjusted))
    return adjusted.quantize(Decimal("0.0001")), f"距历史高点回撤 {drawdown * 100:.1f}%"


def cash_benchmark(
    amounts: Sequence[Tuple[date, Decimal]],
    end: date,
    annual_rate: Decimal = Decimal("0.015"),
) -> Dict[str, Decimal]:
    """机会成本基准：同样的扣款若放进按固定年化复利的现金/货基账户，期末值多少。

    这是**假设值**，不是真实货基收益；页面必须标注年化假设，供用户自行调整。

    Args:
        amounts: ``(扣款日, 金额)``。
        end: 期末日。
        annual_rate: 假设年化（0.015 表示 1.5%）。

    Returns:
        ``{invested, finalValue, profit, returnRate}``。
    """
    invested = sum((a for _, a in amounts), Decimal("0"))
    rate = 1.0 + float(annual_rate)
    final = Decimal("0")
    for day, amount in amounts:
        years = max(0.0, float((end - day).days) / 365.0)
        final += amount * Decimal(str(rate ** years))
    final = final.quantize(Decimal("0.01"))
    profit = (final - invested).quantize(Decimal("0.01"))
    pct = ((profit / invested) * Decimal(100)).quantize(Decimal("0.01")) if invested > 0 else Decimal("0")
    return {"invested": invested, "finalValue": final, "profit": profit, "returnRate": pct}


def asset_state(
    nav: Sequence[NavPoint], end: date, window_days: int = 250
) -> Dict[str, Optional[Decimal]]:
    """从净值序列算「资产状态量」，用于替代会误导的红绿灯结论。

    返回：当前回撤、相对 MA250 偏离、近 1 年 / 3 年涨幅、近 1 年年化波动率。
    全部是**描述性状态**，不含「贵/便宜」「该买/该卖」判断。
    """
    usable = [p for p in nav if p.day <= end and p.value and p.value > 0]
    if len(usable) < 2:
        return {}
    values = [p.value for p in usable]
    last = values[-1]
    idx = len(values) - 1
    peak = max(values)
    drawdown = ((peak - last) / peak * Decimal(100)).quantize(Decimal("0.01"))
    ma = moving_average(values, idx, window_days)
    above_ma = ((last - ma) / ma * Decimal(100)).quantize(Decimal("0.01")) if ma else None

    def change(n: int) -> Optional[Decimal]:
        if len(values) <= n:
            return None
        base = values[-1 - n]
        if base <= 0:
            return None
        return ((last - base) / base * Decimal(100)).quantize(Decimal("0.01"))

    volatility: Optional[Decimal] = None
    if len(values) > window_days:
        chunk = values[-window_days - 1 :]
        returns = [
            (chunk[i] - chunk[i - 1]) / chunk[i - 1] for i in range(1, len(chunk)) if chunk[i - 1] > 0
        ]
        if len(returns) > 1:
            mean = sum(returns, Decimal("0")) / Decimal(len(returns))
            var = sum((r - mean) ** 2 for r in returns) / Decimal(len(returns) - 1)
            volatility = (var.sqrt() * Decimal(244).sqrt() * Decimal(100)).quantize(Decimal("0.01"))

    return {
        "currentDrawdown": drawdown,
        "aboveMa250": above_ma,
        "return1y": change(window_days),
        "return3y": change(window_days * 3),
        "volatility1y": volatility,
        "latestNav": last,
    }


def _index_before(index_days: Sequence[date], day: date) -> Optional[int]:
    """找 <= day 的最后一个指数日下标（用于取 T-1 信号）。"""
    idx = bisect_right(index_days, day) - 1
    return idx if idx >= 0 else None


def run_plan(
    plan: DcaPlan,
    nav: Sequence[NavPoint],
    index: Sequence[IndexPoint],
    start: date,
    end: date,
) -> DcaResult:
    """跑一个方案的定投回测。

    Args:
        plan: 方案。
        nav: 基金复权净值全序列（升序，含预热段）。
        index: 参考指数日线全序列（升序，含预热段）；MA_INDEX 用。
        start: 回测起点（不含）。
        end: 回测终点（含）。

    Returns:
        ``DcaResult``。
    """
    result = DcaResult(plan_id=plan.id, label=plan.label, frequency=plan.frequency, strategy=plan.strategy)
    trade_days = [_as_day(p.day) for p in nav]
    schedule = generate_schedule(
        trade_days, start, end, plan.frequency, plan.weekday, plan.day_of_month
    )
    if not schedule:
        result.warnings.append("所选区间内没有可执行的扣款日")
        return result

    nav_values = [p.value for p in nav]
    unit_values = [p.unit if p.unit and p.unit > 0 else p.value for p in nav]
    dividends = [p.dividend if p.dividend and p.dividend > Decimal("0.0001") else Decimal("0") for p in nav]
    split_ratios = [
        p.split_ratio if p.split_ratio and p.split_ratio > 0 else Decimal("1") for p in nav
    ]
    index_days = [_as_day(p.day) for p in index]
    index_values = [p.close for p in index]
    window = plan.ma_window if plan.ma_window in MA_WINDOWS else 250
    use_index = plan.strategy == STRATEGY_MA_INDEX
    signal_values = index_values if use_index else nav_values
    signal_days = index_days if use_index else trade_days
    cash_mode = plan.dividend_mode == DIV_CASH and any(dividends)

    if plan.strategy in (STRATEGY_MA_INDEX, STRATEGY_MA_NAV) and len(signal_values) < window:
        result.warnings.append(f"参考序列不足 {window} 日，智能策略退化为定额")
    if use_index and not index_values:
        result.warnings.append("指数数据不可用，智能策略退化为定额")
    if plan.dividend_mode == DIV_CASH and not cash_mode:
        result.warnings.append("所选区间内无现金分红记录，现金分红口径与红利再投资等价")
    split_days = [
        day for pos, day in enumerate(trade_days)
        if start <= day <= end and split_ratios[pos] != Decimal("1")
    ]
    if cash_mode and split_days:
        result.warnings.append(
            f"区间内有 {len(split_days)} 次份额折算/分拆，现金分红口径已按比例调整持仓份额"
        )

    # 历史高点前缀最大值，供回撤加仓策略用（含预热段，趋势资产才有意义）
    prefix_peak: List[Decimal] = []
    running_peak = Decimal("0")
    for v in nav_values:
        running_peak = max(running_peak, v)
        prefix_peak.append(running_peak)

    day_to_pos = {d: i for i, d in enumerate(trade_days)}
    schedule_amounts: Dict[date, Decimal] = {}
    flows: List[Tuple[date, Decimal]] = []
    for day in schedule:
        pos = day_to_pos.get(day)
        if pos is None:
            continue
        rate = Decimal("1.0")
        if plan.strategy in (STRATEGY_MA_INDEX, STRATEGY_MA_NAV) and signal_values:
            # T 日的信号取 T-1 日（支付宝慧定投口径）
            sig_idx = _index_before(signal_days, day - timedelta(days=1))
            if sig_idx is not None and sig_idx >= window - 1:
                ma = moving_average(signal_values, sig_idx, window)
                amp = amplitude(signal_values, sig_idx)
                rate, _reason = deduction_rate(signal_values[sig_idx], ma, amp, plan.intensity)
        elif plan.strategy == STRATEGY_DRAWDOWN:
            sig_idx = _index_before(trade_days, day - timedelta(days=1))
            if sig_idx is not None:
                rate, _reason = deduction_rate_drawdown(
                    nav_values[sig_idx], prefix_peak[sig_idx], plan.intensity
                )
        amount = (plan.base_amount * rate).quantize(Decimal("0.01"))
        schedule_amounts[day] = amount
        flows.append((day, amount))

    if not schedule_amounts:
        result.warnings.append("所选区间内没有可执行的扣款日")
        return result

    # 按**每个交易日**推进，而不是只在扣款日打点：
    # 一次性买入方案也有一条完整曲线，且现金分红能按当日持有份额结算。
    shares = Decimal("0")
    cash = Decimal("0")
    invested = Decimal("0")
    cashflows: List[Tuple[date, Decimal]] = []
    value_curve: List[Tuple[date, Decimal, Decimal]] = []
    peak = Decimal("0")
    max_dd = Decimal("0")
    amounts: List[Decimal] = []

    for pos, day in enumerate(trade_days):
        if day < start or day > end:
            continue
        # 份额折算/分拆日：先按比例放大/缩小既有持仓份额，当日买入按折算后
        # 的单位净值成交，因此先调份额再走分红与扣款。
        if cash_mode and split_ratios[pos] != Decimal("1"):
            shares *= split_ratios[pos]
        # 先按「扣款前份额」结算当日分红（除息日口径）
        if cash_mode and dividends[pos] > 0:
            cash += shares * dividends[pos]
        if day in schedule_amounts:
            amount = schedule_amounts[day]
            price = unit_values[pos] if cash_mode else nav_values[pos]
            if price and price > 0:
                shares += amount / price
                invested += amount
                amounts.append(amount)
                cashflows.append((day, -amount))
        price_now = unit_values[pos] if cash_mode else nav_values[pos]
        value = shares * price_now + (cash if cash_mode else Decimal("0"))
        peak = max(peak, value)
        if peak > 0:
            max_dd = max(max_dd, (peak - value) / peak)
        value_curve.append((day, invested, value))

    if not amounts:
        result.warnings.append("没有成功执行的扣款")
        return result

    last_idx = bisect_right(trade_days, end) - 1
    if last_idx < 0:
        last_idx = len(nav) - 1
    end_price = unit_values[last_idx] if cash_mode else nav_values[last_idx]
    final_value = shares * end_price + (cash if cash_mode else Decimal("0"))
    cashflows.append((trade_days[last_idx], final_value))

    result.invested = invested.quantize(Decimal("0.01"))
    result.final_value = final_value.quantize(Decimal("0.01"))
    result.profit = (final_value - invested).quantize(Decimal("0.01"))
    result.return_rate = (
        ((final_value - invested) / invested * Decimal(100)).quantize(Decimal("0.01"))
        if invested > 0 else Decimal("0")
    )
    result.annualized = xirr(cashflows)
    result.max_drawdown = (max_dd * Decimal(100)).quantize(Decimal("0.01"))
    result.contributions = len(amounts)
    result.avg_amount = (invested / Decimal(len(amounts))).quantize(Decimal("0.01"))
    result.min_amount = min(amounts)
    result.max_amount = max(amounts)
    result.dividend_cash = cash.quantize(Decimal("0.01"))
    result.curve = value_curve
    result.contribution_flows = flows
    return result


def thin_curve(
    curve: Sequence[Tuple[date, Decimal, Decimal]], limit: int = 400
) -> List[Tuple[date, Decimal, Decimal]]:
    """等距抽稀曲线，保留首尾点，避免回传几千个点。"""
    if len(curve) <= limit:
        return list(curve)
    step = len(curve) / limit
    out = [curve[int(i * step)] for i in range(limit)]
    if out[-1] != curve[-1]:
        out[-1] = curve[-1]
    return out


def robustness(
    plans: Sequence[DcaPlan],
    nav: Sequence[NavPoint],
    index: Sequence[IndexPoint],
    start: date,
    end: date,
    *,
    step_months: int = 6,
    min_years: int = 2,
) -> Dict[str, dict]:
    """多起点稳健性检验：避免「换一个起止区间结论就反转」的单点结论。

    从 ``start`` 起每 ``step_months`` 个月取一个新起点，要求到 ``end`` 至少
    ``min_years`` 年，对每个方案各跑一次，统计收益率均值、最好/最差与
    「跑赢定额方案的胜率」。

    Returns:
        ``{plan_id: {windows, avgReturnRate, bestRate, worstRate, winRateVsFixed}}``。
    """
    starts: List[date] = []
    cursor = start
    while True:
        candidate_end_ok = (
            date(cursor.year + min_years, cursor.month, min(cursor.day, 28)) <= end
        )
        if not candidate_end_ok:
            break
        starts.append(cursor)
        month = cursor.month + step_months
        year = cursor.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        cursor = date(year, month, min(cursor.day, 28))
    if not starts:
        starts = [start]

    collected: Dict[str, List[Decimal]] = {p.id: [] for p in plans}
    fixed_rates: List[Decimal] = []
    fixed_plan = next((p for p in plans if p.strategy == STRATEGY_FIXED), None)

    for s in starts:
        if fixed_plan is not None:
            fixed_rates.append(run_plan(fixed_plan, nav, index, s, end).return_rate)
        for plan in plans:
            collected[plan.id].append(run_plan(plan, nav, index, s, end).return_rate)

    out: Dict[str, dict] = {}
    for plan in plans:
        rates = collected[plan.id]
        if fixed_rates and len(fixed_rates) == len(rates) and fixed_plan is not None and plan.id != fixed_plan.id:
            wins = sum(1 for r, f in zip(rates, fixed_rates) if r > f)
        else:
            wins = -1  # 定额基准方案自身不参与「跑赢定额」统计
        comparable = wins >= 0 and bool(fixed_rates)
        out[plan.id] = {
            "windows": len(rates),
            "avgReturnRate": (sum(rates, Decimal("0")) / Decimal(len(rates))).quantize(Decimal("0.01")),
            "bestRate": max(rates),
            "worstRate": min(rates),
            "winRateVsFixed": (
                (Decimal(wins) / Decimal(len(rates)) * Decimal(100)).quantize(Decimal("0.01"))
                if comparable else None
            ),
        }
    return out
