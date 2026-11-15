"""股息率与股债利差计算（纯函数）。

模块: domain.dividend
作者: WorkBuddy
创建/更新时间: 2026-11-15（2026-11-15 修正年度口径）

## 为什么不用「过去 365 天滚动求和」（已废弃的做法）

第一版用的是「除息日往前 365 天的分红之和」。实测平安银行 000001 就露馅了：

    2024-06-14  2023年报  0.719 元/股
    2024-10-10  2024中报  0.246 元/股
    2025-06-12  2024年报  0.362 元/股

在 2025-06-12 这一天，365 天窗口里同时装着 **2023 年报 + 2024 中报 + 2024 年报**，
合计 1.327 元/股 —— 把**两个年度**的分红加在了一起，股息率瞬间虚高；
两天后 0.719 满 365 天被剔除，立刻掉回 5% 左右。表现为图上莫名其妙的尖峰和跳水。

## 现在的口径：按报告期归集「最近一个完整年度」

1. 每条分红都带**报告期**（年报是 12-31，中报是 06-30）；
2. 把同一年度的年报 + 中报（+ 季报）**加总**，得到该年度的分红总额；
3. 某个交易日的股息率 = **「最近一个年报已除息的年度」的分红总额 ÷ 当日股价**。

平安银行的实际效果：
    2024-06-14 ~ 2025-06-11  用 2023 年度 0.719 元
    2025-06-12 ~ 2026-06-11  用 2024 年度 0.246+0.362 = 0.608 元
    2026-06-12 起            用 2025 年度 0.236+0.360 = 0.596 元

跳变只发生在**年报除息日**（一年一次），幅度即真实的分红变化，
既不会被「一年两次分红」放大，也不会因为除息日漂移出现空窗。

## 其他约定
    - 股价用**不复权价**（股息率的分母是市场价）；
    - 只统计已实施（已除息）的分红，送转股不计入；
    - 区间起点早于「第一个年报除息日」时，该段股息率为 ``None``（没有可比年度，
      不拿半年的中报冒充全年）；**没有分红是真实的 0，缺数据才是 None**。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

PERCENT = Decimal("100")
ANNUAL_MONTH_DAY = (12, 31)


@dataclass(frozen=True)
class DividendEvent:
    """一次已实施的分红。

    Attributes:
        ex_date: 除息日。
        per_share: 每股税前现金分红（元）。
        report_date: 分红所属报告期（年报 12-31 / 中报 06-30 / 季报）。
    """

    ex_date: date
    per_share: Decimal
    report_date: date

    @property
    def is_annual(self) -> bool:
        """是否为年报分红（决定年度切换的锚点）。"""
        return (self.report_date.month, self.report_date.day) == ANNUAL_MONTH_DAY


def annual_totals(events: Sequence[DividendEvent]) -> Dict[int, Decimal]:
    """按报告年度归集分红总额（只统计已发生的分红，调用方负责筛选）。"""
    totals: Dict[int, Decimal] = {}
    for event in events:
        year = event.report_date.year
        totals[year] = totals.get(year, Decimal("0")) + event.per_share
    return totals


def build_annual_dividend_series(
    days: Sequence[date], events: Sequence[DividendEvent]
) -> List[Optional[Decimal]]:
    """算每个交易日的「最近一个完整年度的每股分红」。

    Args:
        days: 交易日（升序）。
        events: 已实施分红（任意顺序）。

    Returns:
        与 ``days`` 等长的序列。区间起点早于第一个年报除息日时为 ``None``。
        若公司从未分红，则全程为 ``Decimal(0)``（这是事实，不是缺数据）。
    """
    ordered = sorted(events, key=lambda e: e.ex_date)
    if not ordered:
        return [Decimal("0") for _ in days]

    annual_events = [e for e in ordered if e.is_annual]
    out: List[Optional[Decimal]] = []
    for day in days:
        # 该日之前最近一次年报分红 —— 它决定用哪个年度的总额
        anchor: Optional[DividendEvent] = None
        for event in annual_events:
            if event.ex_date <= day:
                anchor = event
            else:
                break
        if anchor is None:
            out.append(None)
            continue
        year = anchor.report_date.year
        total = Decimal("0")
        for event in ordered:
            if event.report_date.year != year:
                continue
            if event.ex_date > day:
                break  # 同年度还有没除息的部分（如年报已分、中报未分），不提前计入
            total += event.per_share
        out.append(total)
    return out


def build_yield_series(
    days: Sequence[date],
    closes: Sequence[Optional[Decimal]],
    dividend: Sequence[Optional[Decimal]],
) -> List[Optional[Decimal]]:
    """股息率序列（%）。缺股价或没有可比年度时为 None。"""
    out: List[Optional[Decimal]] = []
    for close, value in zip(closes, dividend):
        if close is None or close <= 0 or value is None:
            out.append(None)
            continue
        out.append((value / close * PERCENT).quantize(Decimal("0.0001")))
    return out


def build_spread_series(
    yields: Sequence[Optional[Decimal]], rates: Sequence[Optional[Decimal]]
) -> List[Optional[Decimal]]:
    """利差序列（百分点）：股息率 − 利率。任一侧缺失则为 None。"""
    out: List[Optional[Decimal]] = []
    for y, r in zip(yields, rates):
        out.append(None if y is None or r is None else (y - r).quantize(Decimal("0.0001")))
    return out


def percentile_rank(values: Sequence[Optional[Decimal]], current: Optional[Decimal]) -> Optional[Decimal]:
    """当前值在区间内的分位（0~100）。样本少于 20 个不计算。"""
    usable = [v for v in values if v is not None]
    if current is None or len(usable) < 20:
        return None
    below = sum(1 for v in usable if v <= current)
    return (Decimal(below) / Decimal(len(usable)) * PERCENT).quantize(Decimal("0.01"))


def summarize(values: Sequence[Optional[Decimal]]) -> Dict[str, Optional[Decimal]]:
    """统计一组序列：最新、均值、最小、最大、当前分位。"""
    usable = [v for v in values if v is not None]
    if not usable:
        return {"latest": None, "average": None, "min": None, "max": None, "percentile": None}
    latest = usable[-1]
    return {
        "latest": latest,
        "average": (sum(usable, Decimal("0")) / Decimal(len(usable))).quantize(Decimal("0.0001")),
        "min": min(usable),
        "max": max(usable),
        "percentile": percentile_rank(usable, latest),
    }
