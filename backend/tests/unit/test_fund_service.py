"""基金服务里的纯计算单测：均线、当前位置分位、缓存新鲜度。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from app.domain.models import FundNav
from app.dto.fund import FundNavChartQuery
from app.service.fund_service import _moving_averages, _percentile_rank
from app.service.fund_service import FundService


def _rows(values, start=datetime(2020, 1, 1)):
    """构造不入库的 ORM 行，供纯函数测试使用。"""
    out = []
    for i, v in enumerate(values):
        out.append(
            FundNav(
                fund_code="110022",
                trade_date=start + timedelta(days=i),
                unit_nav=Decimal(v),
                cumulative_nav=Decimal(v),
                adjusted_nav=Decimal(v),
                daily_growth=Decimal("0"),
            )
        )
    return out


class TestMovingAverages:
    def test_window_not_filled_returns_none(self) -> None:
        rows = _rows(["1.0000"] * 10)
        result = _moving_averages(rows, "CUMULATIVE")
        assert all(v == (None, None) for v in result.values())

    def test_ma120_appears_at_120th_point(self) -> None:
        values = ["1.0000"] * 119 + ["2.0000"] + ["1.0000"] * 5
        rows = _rows(values)
        result = _moving_averages(rows, "CUMULATIVE")
        by_date = {r.trade_date: result[r.trade_date] for r in rows}
        assert by_date[rows[118].trade_date] == (None, None)
        # 第 120 个点起 MA120 有值；窗口内混入一个 2.0000，均值略高于 1
        ma120, ma250 = by_date[rows[119].trade_date]
        assert ma120 is not None and ma120 > Decimal("1.0000")
        assert ma250 is None, "样本不足 250 时 MA250 必须仍是 None"

    def test_constant_series_equals_value(self) -> None:
        rows = _rows(["3.5000"] * 260)
        result = _moving_averages(rows, "UNIT")
        last = result[rows[-1].trade_date]
        assert last == (Decimal("3.5000"), Decimal("3.5000"))

    def test_missing_value_breaks_window(self) -> None:
        values = ["1.0000"] * 260
        rows = _rows(values)
        rows[200].cumulative_nav = None
        result = _moving_averages(rows, "CUMULATIVE")
        # 含空值的窗口不该用 0 补齐（那会把均线拉低，等于伪造数据）
        assert result[rows[200].trade_date] == (None, None)
        # 空值之前的最后一个窗口不含空值，MA120 仍应正常给出。
        assert result[rows[199].trade_date][0] == Decimal("1.0000")

    def test_uses_selected_nav_type(self) -> None:
        rows = _rows(["1.0000"] * 130)
        for r in rows:
            r.unit_nav = Decimal("9.0000")
        result = _moving_averages(rows, "UNIT")
        assert result[rows[-1].trade_date][0] == Decimal("9.0000")


class TestPercentileRank:
    def test_midrank(self) -> None:
        values = [Decimal(str(v)) for v in (1, 2, 3, 4, 5)]
        assert _percentile_rank(values, Decimal("4")) == Decimal("70.00")
        assert _percentile_rank(values, Decimal("1")) == Decimal("10.00")
        assert _percentile_rank(values, Decimal("5")) == Decimal("90.00")

    def test_all_equal(self) -> None:
        values = [Decimal("2.0000")] * 4
        assert _percentile_rank(values, Decimal("2.0000")) == Decimal("50.00")

    def test_empty(self) -> None:
        assert _percentile_rank([], Decimal("1")) == Decimal("0")


class TestFreshness:
    """末端新鲜度：历史终点看覆盖，今天看净值公布滞后。"""

    def _query(self, end: date) -> FundNavChartQuery:
        return FundNavChartQuery(start=end - timedelta(days=365), end=end)

    def test_historical_window_covered(self) -> None:
        svc = FundService(provider=None)  # type: ignore[arg-type]
        q = self._query(date(2020, 12, 31))
        assert svc._is_fresh(datetime(2021, 6, 1), q) is True
        assert svc._is_fresh(datetime(2020, 1, 1), q) is False

    def test_no_rows_is_stale(self) -> None:
        svc = FundService(provider=None)  # type: ignore[arg-type]
        assert svc._is_fresh(None, self._query(date.today())) is False

    def test_today_requires_recent_nav(self) -> None:
        svc = FundService(provider=None)  # type: ignore[arg-type]
        q = self._query(date.today())
        recent = datetime.combine(date.today() - timedelta(days=2), datetime.min.time())
        old = datetime.combine(date.today() - timedelta(days=30), datetime.min.time())
        assert svc._is_fresh(recent, q) is True
        assert svc._is_fresh(old, q) is False
