"""DTO 校验单元测试。

用途: 验证入参校验、区间约束、代码长度与 clientId 形态。
模块: tests.unit.test_dto
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.enums import Adjust, BandMethod, Market, Metric
from app.dto.chart import ValuationChartQuery
from app.dto.stock import SearchHistoryCreate, SearchHistoryQuery, StockSearchQuery


class TestStockSearchQuery:
    """搜索参数校验。"""

    def test_defaults(self) -> None:
        """默认市场 ALL、limit 10。"""
        q = StockSearchQuery(q="600519")
        assert q.market == "ALL"
        assert q.limit == 10

    def test_trims_whitespace(self) -> None:
        """首尾空白被去除。"""
        assert StockSearchQuery(q="  ZSYH  ").q == "ZSYH"

    def test_rejects_blank(self) -> None:
        """空白关键字被拒绝。"""
        with pytest.raises(ValidationError):
            StockSearchQuery(q="   ")

    def test_rejects_illegal_chars(self) -> None:
        """含特殊字符的关键字被拒绝（防注入）。"""
        with pytest.raises(ValidationError):
            StockSearchQuery(q="600519'; DROP TABLE stocks;--")

    def test_rejects_overlong(self) -> None:
        """超长关键字被拒绝。"""
        with pytest.raises(ValidationError):
            StockSearchQuery(q="A" * 21)

    def test_limit_bounds(self) -> None:
        """limit 必须在 1..20。"""
        with pytest.raises(ValidationError):
            StockSearchQuery(q="A", limit=0)
        with pytest.raises(ValidationError):
            StockSearchQuery(q="A", limit=21)


class TestStockBriefMarketRules:
    """市场与代码长度的一致性。"""

    def test_a_share_code_must_be_six_digits(self) -> None:
        """A 股代码必须 6 位。"""
        from app.dto.stock import StockBrief

        assert StockBrief(market=Market.A_SHARE, code="600519", name="贵州茅台").code == "600519"
        with pytest.raises(ValidationError):
            StockBrief(market=Market.A_SHARE, code="60051", name="X")

    def test_hk_code_must_be_five_digits(self) -> None:
        """港股代码必须 5 位。"""
        from app.dto.stock import StockBrief

        assert StockBrief(market=Market.HK, code="00700", name="腾讯控股").code == "00700"
        with pytest.raises(ValidationError):
            StockBrief(market=Market.HK, code="700", name="X")


class TestSearchHistoryCreate:
    """搜索历史写入校验。"""

    def test_valid_payload(self) -> None:
        """合法请求体通过校验。"""
        p = SearchHistoryCreate(
            clientId="abc12345-xyz", market=Market.A_SHARE, code="600519", name="贵州茅台"
        )
        assert p.code == "600519"

    def test_rejects_short_client_id(self) -> None:
        """过短 clientId 被拒绝。"""
        with pytest.raises(ValidationError):
            SearchHistoryCreate(clientId="abc", market=Market.A_SHARE, code="600519", name="X")

    def test_rejects_illegal_client_id_chars(self) -> None:
        """含非法字符的 clientId 被拒绝。"""
        with pytest.raises(ValidationError):
            SearchHistoryCreate(
                clientId="bad client id!", market=Market.A_SHARE, code="600519", name="X"
            )

    def test_rejects_wrong_code_length(self) -> None:
        """代码长度与市场不符时被拒绝。"""
        with pytest.raises(ValidationError):
            SearchHistoryCreate(clientId="abc12345", market=Market.HK, code="600519", name="X")

    def test_history_query_limit(self) -> None:
        """历史查询 limit 默认 5，上限 50（前端取 24 条铺满 3 行）。"""
        assert SearchHistoryQuery(clientId="abc12345").limit == 5
        assert SearchHistoryQuery(clientId="abc12345", limit=24).limit == 24
        with pytest.raises(ValidationError):
            SearchHistoryQuery(clientId="abc12345", limit=51)


class TestValuationChartQuery:
    """图表查询参数校验。"""

    def test_defaults(self) -> None:
        """默认前复权、PE、分位法、P80/P20。"""
        q = ValuationChartQuery(start="2024-01-01", end="2026-01-01")
        assert q.adjust == "QFQ"
        assert q.activeMetric == "PE"
        assert q.bandMethod == "QUANTILE"
        assert q.highPercentile == Decimal("0.8")
        assert q.lowPercentile == Decimal("0.2")

    def test_percentiles_are_decimal_not_float(self) -> None:
        """分位参数必须是 Decimal，避免浮点噪声。"""
        q = ValuationChartQuery(start="2024-01-01", end="2025-01-01", highPercentile="0.75")
        assert isinstance(q.highPercentile, Decimal)
        assert q.highPercentile == Decimal("0.75")

    def test_start_after_end_rejected(self) -> None:
        """起始晚于结束被拒绝。"""
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2026-01-01", end="2024-01-01")

    def test_span_over_limit_rejected(self) -> None:
        """跨度超过 20 年被拒绝。"""
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2000-01-01", end="2026-01-01")

    def test_low_must_be_below_high(self) -> None:
        """低估分位必须小于高估分位。"""
        with pytest.raises(ValidationError):
            ValuationChartQuery(
                start="2024-01-01", end="2025-01-01",
                highPercentile="0.3", lowPercentile="0.4",
            )

    def test_percentile_range_enforced(self) -> None:
        """高估分位下限 0.5，低估分位上限 0.5。"""
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2024-01-01", end="2025-01-01", highPercentile="0.4")
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2024-01-01", end="2025-01-01", lowPercentile="0.9")

    def test_datetime_properties(self) -> None:
        """start_dt / end_dt 为 00:00:00 的 datetime，日期部分与入参一致。"""
        q = ValuationChartQuery(start="2024-03-05", end="2024-06-07")
        assert isinstance(q.start_dt, datetime)
        assert q.start_dt.date() == date(2024, 3, 5)
        assert (q.start_dt.hour, q.start_dt.minute, q.start_dt.second) == (0, 0, 0)
        assert q.end_dt.date() == date(2024, 6, 7)

    def test_tz_offset_bounds(self) -> None:
        """时区偏移必须落在 [-720, 840] 分钟。"""
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2024-01-01", end="2025-01-01", tzOffsetMinutes=1000)

    def test_adjust_enum_values(self) -> None:
        """复权方式仅接受 QFQ / NONE / HFQ。"""
        for v in (Adjust.QFQ, Adjust.NONE, Adjust.HFQ):
            assert ValuationChartQuery(start="2024-01-01", end="2025-01-01", adjust=v).adjust == v.value
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2024-01-01", end="2025-01-01", adjust="BAD")

    def test_metric_enum_values(self) -> None:
        """指标仅接受 PRICE / PE / PB。"""
        for v in (Metric.PRICE, Metric.PE, Metric.PB):
            assert ValuationChartQuery(
                start="2024-01-01", end="2025-01-01", activeMetric=v
            ).activeMetric == v.value
        with pytest.raises(ValidationError):
            ValuationChartQuery(start="2024-01-01", end="2025-01-01", activeMetric="ROE")

    def test_band_method_default(self) -> None:
        """估值带算法默认为 QUANTILE。"""
        q = ValuationChartQuery(start="2024-01-01", end="2025-01-01", bandMethod=BandMethod.QUANTILE)
        assert q.bandMethod == "QUANTILE"
