"""模拟定投回测引擎单测（纯函数，不访问网络 / DB）。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domain.dca import (
    DcaPlan,
    IndexPoint,
    NavPoint,
    amplitude,
    asset_state,
    cash_benchmark,
    deduction_rate,
    deduction_rate_drawdown,
    generate_schedule,
    moving_average,
    robustness,
    run_plan,
    thin_curve,
    xirr,
)


def _weekdays(start: date, count: int):
    out, cur = [], start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


class TestSchedule:
    """支付宝协议：非交易日顺延、重合只扣一次、起始日不扣款。"""

    DAYS = _weekdays(date(2024, 1, 1), 60)

    def test_daily_uses_all_trade_days_after_start(self) -> None:
        s = generate_schedule(self.DAYS, date(2024, 1, 1), date(2024, 1, 31), "DAILY")
        assert date(2024, 1, 1) not in s, "起始日不应扣款"
        assert len(s) == len([d for d in self.DAYS if date(2024, 1, 1) < d <= date(2024, 1, 31)])

    def test_weekly_hits_requested_weekday(self) -> None:
        s = generate_schedule(self.DAYS, date(2024, 1, 1), date(2024, 2, 29), "WEEKLY", weekday=2)
        assert len(s) >= 8
        assert all(d.weekday() == 2 for d in s), "周三定投应全部落在周三"

    def test_biweekly_is_half_of_weekly(self) -> None:
        end = date(2024, 2, 29)
        w = generate_schedule(self.DAYS, date(2024, 1, 1), end, "WEEKLY", weekday=2)
        b = generate_schedule(self.DAYS, date(2024, 1, 1), end, "BIWEEKLY", weekday=2)
        assert len(b) == pytest.approx(len(w) / 2, abs=1)

    def test_monthly_uses_day_of_month(self) -> None:
        s = generate_schedule(self.DAYS, date(2024, 1, 1), date(2024, 2, 29), "MONTHLY", day_of_month=5)
        assert [d.day for d in s] == [5, 5]

    def test_non_trading_day_is_postponed(self) -> None:
        # 2024-01-06 是周六，应顺延到 1/8 周一
        s = generate_schedule(self.DAYS, date(2024, 1, 1), date(2024, 1, 31), "MONTHLY", day_of_month=6)
        assert s == [date(2024, 1, 8)]

    def test_non_trading_day_is_postponed_and_deduped(self) -> None:
        # 1/1 假设为休市日：周一定投的 1/1 应顺延到下一个交易日 1/3，
        # 且结果里不能出现重复扣款日。
        days = [date(2024, 1, 3), date(2024, 1, 8), date(2024, 1, 10)]
        s = generate_schedule(days, date(2023, 12, 31), date(2024, 1, 31), "WEEKLY", weekday=0)
        assert s == [date(2024, 1, 3), date(2024, 1, 8)]
        assert len(s) == len(set(s))

    def test_invalid_frequency_raises(self) -> None:
        with pytest.raises(ValueError):
            generate_schedule(self.DAYS, date(2024, 1, 1), date(2024, 2, 1), "YEARLY")


class TestSignals:
    VALUES = [Decimal(str(100 + i)) for i in range(30)]

    def test_moving_average_needs_full_window(self) -> None:
        assert moving_average(self.VALUES, 8, 10) is None
        assert moving_average(self.VALUES, 9, 10) == Decimal("104.5")

    def test_amplitude(self) -> None:
        amp = amplitude(self.VALUES, 29, 10)
        assert amp is not None and amp > 0

    def test_above_ma_reduces_amount(self) -> None:
        rate, _ = deduction_rate(Decimal("110"), Decimal("100"), Decimal("0.02"))
        assert rate == Decimal("0.9000")
        rate, _ = deduction_rate(Decimal("200"), Decimal("100"), Decimal("0.02"))
        assert rate == Decimal("0.7000")

    def test_below_ma_calm_market_increases(self) -> None:
        rate, _ = deduction_rate(Decimal("97"), Decimal("100"), Decimal("0.02"))
        assert rate == Decimal("1.8000")

    def test_below_ma_volatile_market_waits(self) -> None:
        rate, reason = deduction_rate(Decimal("97"), Decimal("100"), Decimal("0.08"))
        assert rate == Decimal("0.6000")
        assert "观望" in reason

    def test_rate_capped_at_official_range(self) -> None:
        rate, _ = deduction_rate(Decimal("40"), Decimal("100"), Decimal("0.01"), Decimal("1.5"))
        assert rate <= Decimal("2.1000")
        assert rate >= Decimal("0.5000")

    def test_intensity_moves_toward_base(self) -> None:
        conservative, _ = deduction_rate(Decimal("97"), Decimal("100"), Decimal("0.02"), Decimal("0.5"))
        aggressive, _ = deduction_rate(Decimal("97"), Decimal("100"), Decimal("0.02"), Decimal("1.5"))
        assert conservative < aggressive

    def test_missing_ma_falls_back_to_base(self) -> None:
        rate, reason = deduction_rate(Decimal("100"), None, None)
        assert rate == Decimal("1.00") and "不足" in reason


class TestMetrics:
    def test_xirr(self) -> None:
        value = xirr([
            (date(2020, 1, 1), Decimal("-1000")),
            (date(2021, 1, 1), Decimal("-1000")),
            (date(2022, 1, 1), Decimal("2400")),
        ])
        assert value is not None and Decimal("10") < value < Decimal("16")

    def test_xirr_needs_two_flows(self) -> None:
        assert xirr([(date(2020, 1, 1), Decimal("-100"))]) is None

    def test_thin_curve_keeps_endpoints(self) -> None:
        curve = [(date(2020, 1, 1) + timedelta(days=i), Decimal(i), Decimal(i * 2)) for i in range(1000)]
        out = thin_curve(curve, 50)
        assert len(out) == 50
        assert out[-1] == curve[-1]


class TestRunPlan:
    def _nav(self, n: int = 300, growth: bool = False) -> list[NavPoint]:
        start = date(2019, 1, 1)
        days = _weekdays(start, n)
        return [
            NavPoint(day=d, value=Decimal("1.0000") * (Decimal("1") + Decimal("0.001") * i) if growth else Decimal("1.0000"))
            for i, d in enumerate(days)
        ]

    def _index(self, nav) -> list[IndexPoint]:
        return [IndexPoint(day=p.day, close=Decimal("3000")) for p in nav]

    def _plan(self, **kw) -> DcaPlan:
        base = dict(id="p1", label="每月定额", frequency="MONTHLY", strategy="FIXED",
                    base_amount=Decimal("1000"), day_of_month=5)
        base.update(kw)
        return DcaPlan(**base)

    def test_flat_nav_yields_zero_return(self) -> None:
        nav = self._nav()
        r = run_plan(self._plan(), nav, self._index(nav), date(2019, 1, 1), nav[-1].day)
        assert r.contributions > 0
        assert r.profit == Decimal("0.00")
        assert r.return_rate == Decimal("0.00")

    def test_rising_nav_yields_positive_return(self) -> None:
        nav = self._nav(growth=True)
        r = run_plan(self._plan(), nav, self._index(nav), date(2019, 1, 1), nav[-1].day)
        assert r.profit > 0
        assert r.annualized is not None

    def test_smart_plan_varies_amount(self) -> None:
        nav = self._nav(growth=True)
        # 净值一路上行，指数也同步上行 -> 高于均线的月份应减额
        idx = [IndexPoint(day=p.day, close=p.value * Decimal("3000")) for p in nav]
        r = run_plan(
            self._plan(id="smart", strategy="MA_INDEX", ma_window=180, index_code="HS300"),
            nav, idx, date(2020, 1, 1), nav[-1].day,
        )
        assert r.contributions > 0
        # 只要有一期偏离基准金额，就说明智能扣款确实生效（档位可能整段相同）
        assert r.min_amount != Decimal("1000.00") or r.max_amount != Decimal("1000.00")

    def test_empty_schedule_warns(self) -> None:
        nav = self._nav(20)
        r = run_plan(self._plan(), nav, [], date(2030, 1, 1), date(2030, 2, 1))
        assert r.contributions == 0
        assert r.warnings

    def test_robustness_multiple_windows(self) -> None:
        # 足够长（约 5 年）才能切出多个至少 2 年的起点
        nav = self._nav(1400, growth=True)
        idx = self._index(nav)
        plans = [
            self._plan(id="daily", frequency="DAILY", base_amount=Decimal("100")),
            self._plan(id="monthly", frequency="MONTHLY", base_amount=Decimal("2000")),
        ]
        out = robustness(plans, nav, idx, date(2020, 1, 1), nav[-1].day)
        assert set(out) == {"daily", "monthly"}
        assert out["monthly"]["windows"] > 1
        assert out["monthly"]["winRateVsFixed"] is not None
        # 定额基准方案自身不参与「跑赢定额」统计
        assert out["daily"]["winRateVsFixed"] is None


class TestNewComparisonDimensions:
    """按上一轮方法论建议新增的对比维度。"""

    def test_lump_sum_has_exactly_one_contribution(self) -> None:
        days = _weekdays(date(2024, 1, 1), 100)
        s = generate_schedule(days, date(2024, 1, 1), date(2024, 3, 1), "LUMP_SUM")
        assert len(s) == 1, "期初一次性买入全区间只应扣一次"
        assert s[0] == days[1], "起始日不扣款"

    def test_drawdown_strategy_does_not_assume_mean_reversion(self) -> None:
        # 创新高时按基础金额（不减仓），深回撤时加仓
        assert deduction_rate_drawdown(Decimal("110"), Decimal("100"))[0] == Decimal("1.0000")
        assert deduction_rate_drawdown(Decimal("95"), Decimal("100"))[0] > Decimal("1.0000")
        rate, reason = deduction_rate_drawdown(Decimal("70"), Decimal("100"))
        assert rate <= Decimal("2.1000") and "回撤" in reason

    def test_drawdown_strategy_varies_amount(self) -> None:
        days = _weekdays(date(2020, 1, 1), 600)
        values = []
        for i, d in enumerate(days):
            # 先涨后深跌再修复，产生真实回撤
            wave = Decimal("1.0000") + Decimal("0.001") * i - Decimal("0.30") if 300 <= i < 400 else Decimal("1.0000") + Decimal("0.001") * i
            values.append(max(Decimal("0.5"), wave))
        nav = [NavPoint(day=d, value=v) for d, v in zip(days, values)]
        plan = DcaPlan(
            id="dd", label="回撤加仓", frequency="MONTHLY", strategy="DRAWDOWN",
            base_amount=Decimal("1000"), day_of_month=5,
        )
        r = run_plan(plan, nav, [], days[0], days[-1])
        assert r.contributions > 0
        assert r.min_amount < r.max_amount, "回撤越深买得越多"

    def test_cash_benchmark_is_positive_and_labelled_assumption(self) -> None:
        flows = [
            (date(2020, 1, 5), Decimal("1000")),
            (date(2021, 1, 5), Decimal("1000")),
        ]
        out = cash_benchmark(flows, date(2022, 1, 5), Decimal("0.015"))
        assert out["invested"] == Decimal("2000")
        assert out["finalValue"] > out["invested"]
        assert out["returnRate"] > 0

    def test_asset_state_detects_trending_asset(self) -> None:
        days = _weekdays(date(2019, 1, 1), 900)
        nav = [
            NavPoint(day=d, value=Decimal("1.0000") + Decimal("0.0005") * i)
            for i, d in enumerate(days)
        ]
        state = asset_state(nav, days[-1])
        assert state["aboveMa250"] > 0
        assert state["return3y"] > 0
        assert state["volatility1y"] is not None
        assert state["currentDrawdown"] == Decimal("0.00"), "单调上行应无回撤"

    def test_cash_dividend_differs_from_reinvest(self) -> None:
        days = _weekdays(date(2024, 1, 1), 5)
        nav = [
            NavPoint(day=days[0], value=Decimal("1.0"), unit=Decimal("1.0")),
            NavPoint(day=days[1], value=Decimal("1.1"), unit=Decimal("1.1")),
            NavPoint(day=days[2], value=Decimal("1.2"), unit=Decimal("1.0"), dividend=Decimal("0.2")),
            NavPoint(day=days[3], value=Decimal("1.3"), unit=Decimal("1.1")),
            NavPoint(day=days[4], value=Decimal("1.4"), unit=Decimal("1.2")),
        ]
        base = dict(
            id="p", label="每日定额", frequency="DAILY", strategy="FIXED",
            base_amount=Decimal("1000"),
        )
        start = days[0] - timedelta(days=1)
        reinvest = run_plan(DcaPlan(**base, dividend_mode="REINVEST"), nav, [], start, days[-1])
        cash = run_plan(DcaPlan(**base, dividend_mode="CASH"), nav, [], start, days[-1])
        assert cash.dividend_cash > 0, "现金分红应单独结算"
        assert cash.final_value != reinvest.final_value, "两种分红口径结果应不同"
        assert reinvest.contributions == cash.contributions == 5

class TestSplitAndEventDividend:
    """份额折算/分拆与事件分红的现金分红口径。"""

    def _plan(self, **kw) -> DcaPlan:
        base = dict(
            id="p", label="每日定额", frequency="DAILY", strategy="FIXED",
            base_amount=Decimal("1000"),
        )
        base.update(kw)
        return DcaPlan(**base)

    def test_cash_dividend_applies_split_ratio(self) -> None:
        """折算日持仓份额按比例放大，当期买入按折算后净值成交。"""
        days = _weekdays(date(2024, 1, 1), 5)
        nav = [
            # 起始日的 0.01 分红只用于开启现金口径（当日份额为 0）
            NavPoint(day=days[0], value=Decimal("1.0"), unit=Decimal("1.0"),
                     dividend=Decimal("0.01")),
            NavPoint(day=days[1], value=Decimal("1.0"), unit=Decimal("1.0")),
            NavPoint(day=days[2], value=Decimal("1.0"), unit=Decimal("0.5"),
                     split_ratio=Decimal("2")),
            NavPoint(day=days[3], value=Decimal("1.0"), unit=Decimal("0.5")),
            NavPoint(day=days[4], value=Decimal("1.0"), unit=Decimal("0.5")),
        ]
        cash = run_plan(
            self._plan(dividend_mode="CASH"), nav, [], days[0], days[-1]
        )
        assert cash.invested == Decimal("4000.00")
        # d1 买 1000 份；d2 折算后 2000 份 + 当日买入 2000 份；d3/d4 各 +2000
        # 合计 8000 份 × 0.5 = 4000；不调份额会算成 3500
        assert cash.final_value == Decimal("4000.00")
        assert cash.dividend_cash == Decimal("0.00")
        assert any("份额折算" in w for w in cash.warnings)

    def test_reinvest_unaffected_by_split_ratio(self) -> None:
        """复权口径已含折算，split_ratio 不应被重复应用。"""
        days = _weekdays(date(2024, 1, 1), 5)
        nav = [
            NavPoint(day=days[0], value=Decimal("1.0"), unit=Decimal("1.0")),
            NavPoint(day=days[1], value=Decimal("1.0"), unit=Decimal("1.0")),
            NavPoint(day=days[2], value=Decimal("1.0"), unit=Decimal("0.5"),
                     split_ratio=Decimal("2")),
            NavPoint(day=days[3], value=Decimal("1.0"), unit=Decimal("0.5")),
            NavPoint(day=days[4], value=Decimal("1.0"), unit=Decimal("0.5")),
        ]
        r = run_plan(self._plan(), nav, [], days[0], days[-1])
        assert r.final_value == Decimal("4000.00")

    def test_cash_without_dividend_says_no_record_in_range(self) -> None:
        days = _weekdays(date(2024, 1, 1), 5)
        nav = [NavPoint(day=d, value=Decimal("1.0"), unit=Decimal("1.0")) for d in days]
        r = run_plan(self._plan(dividend_mode="CASH"), nav, [], days[0], days[-1])
        assert any("无现金分红记录" in w for w in r.warnings)

