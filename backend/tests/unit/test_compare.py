"""基金对比计算引擎单测（纯函数）。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.domain.compare import CompareFund, common_calendar, compare


def _weekdays(start: date, n: int) -> list[date]:
    out, cur = [], start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


DAYS = _weekdays(date(2022, 1, 3), 300)


def _fund(code: str, values, days=None) -> CompareFund:
    days = days or DAYS
    return CompareFund(code=code, name=code, category="", points=list(zip(days, values)))


class TestCompare:
    def test_different_nav_scales_are_normalized_to_zero(self) -> None:
        # 一只从 1.0 涨到 1.5，另一只从 4.0 涨到 6.0：净值量级不同但涨幅都是 50%
        a = _fund("A", [Decimal("1.0"), Decimal("1.5")], DAYS[:2])
        b = _fund("B", [Decimal("4.0"), Decimal("6.0")], DAYS[:2])
        out = compare([a, b], None, DAYS[0], DAYS[1])
        assert len(out.series["A"]) == 2
        assert out.series["A"][0][1] == Decimal("0.00")
        assert out.series["B"][0][1] == Decimal("0.00")
        assert out.series["A"][1][1] == out.series["B"][1][1] == Decimal("50.00")
        assert out.metrics[0].total_return == Decimal("50.00")

    def test_common_start_uses_latest_fund(self) -> None:
        # B 从第 10 个交易日才有净值，共同起点必须是第 10 日
        a = _fund("A", [Decimal("1.0") + Decimal("0.01") * i for i in range(len(DAYS))])
        b = _fund("B", [Decimal("2.0") + Decimal("0.01") * i for i in range(len(DAYS) - 40)], DAYS[40:])
        first, days = common_calendar([a, b], DAYS[0], DAYS[-1])
        assert first == DAYS[40]
        assert days[0] == DAYS[40]
        out = compare([a, b], None, DAYS[0], DAYS[-1])
        assert out.start == DAYS[40]
        assert any("共同可比起点" in w for w in out.warnings)

    def test_risk_metrics(self) -> None:
        values = [Decimal("1.0") + Decimal("0.002") * i for i in range(len(DAYS))]
        out = compare([_fund("A", values)], None, DAYS[0], DAYS[-1])
        m = out.metrics[0]
        assert m.total_return > 0
        assert m.max_drawdown == Decimal("0.00"), "单调上行不应有回撤"
        # 线性递增的净值，日收益率仍随基数变大而递减，波动率是很小的正数而非 0
        assert m.volatility is not None and Decimal("0") <= m.volatility < Decimal("1")
        assert m.positive_days == Decimal("100.00")

    def test_max_drawdown_detected(self) -> None:
        values = [Decimal("1.0"), Decimal("1.2"), Decimal("0.6"), Decimal("0.9")]
        out = compare([_fund("A", values, DAYS[:4])], None, DAYS[0], DAYS[3])
        assert out.metrics[0].max_drawdown == Decimal("50.00")

    def test_correlation_perfect_and_inverse(self) -> None:
        up = [Decimal("1.0") + Decimal("0.01") * i for i in range(60)]
        same = [v * Decimal("3") for v in up]
        # 严格反向：让 B 的日收益率恰好等于 A 的日收益率的相反数
        down = [Decimal("2.0")]
        for i in range(1, 60):
            rate = (up[i] - up[i - 1]) / up[i - 1]
            down.append(down[-1] * (Decimal("1") - rate))
        out = compare(
            [_fund("A", up, DAYS[:60]), _fund("B", same, DAYS[:60]), _fund("C", down, DAYS[:60])],
            None, DAYS[0], DAYS[59],
        )
        assert out.correlation[0][1] == Decimal("1.0000")
        assert out.correlation[0][2] == Decimal("-1.0000")

    def test_correlation_needs_enough_samples(self) -> None:
        vals = [Decimal("1.0"), Decimal("1.1"), Decimal("1.2")]
        out = compare(
            [_fund("A", vals, DAYS[:3]), _fund("B", vals, DAYS[:3])], None, DAYS[0], DAYS[2]
        )
        assert out.correlation[0][1] is None
        assert out.correlation[0][0] == Decimal("1.0000")

    def test_stage_returns_missing_when_window_exceeds_range(self) -> None:
        out = compare(
            [_fund("A", [Decimal("1.0") + Decimal("0.001") * i for i in range(len(DAYS))])],
            None, DAYS[0], DAYS[-1],
        )
        assert out.metrics[0].stage["3y"] is None
        assert out.metrics[0].stage["1m"] is not None

    def test_benchmark_series(self) -> None:
        bvals = [Decimal("3000") + Decimal("2") * i for i in range(len(DAYS))]
        bench = CompareFund("HS300", "沪深300", "", list(zip(DAYS, bvals)))
        out = compare(
            [_fund("A", [Decimal("1.0") + Decimal("0.01") * i for i in range(len(DAYS))])],
            bench, DAYS[0], DAYS[-1],
        )
        assert "__benchmark__" in out.series
        assert out.series["__benchmark__"][0][1] == Decimal("0.00")

    def test_no_common_days_returns_warning(self) -> None:
        a = _fund("A", [Decimal("1.0")], DAYS[:1])
        out = compare([a], None, DAYS[0], DAYS[10])
        assert out.series == {}
        assert out.warnings
