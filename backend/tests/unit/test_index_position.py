"""指数位置模块测试（2026-12-29）。

覆盖三层：
    1. 数据源解析：中证 PE 历史字段名是 ``peg``、快照按指数名归位、国债分页按起始日截断；
    2. 仓储合并语义：PE 与 PB/股息率不同源，互不清空；未变化的行不重写；
    3. 服务：分位与窗口、股债利差、上游失败时降级展示本地序列。
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import List, Optional

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.datasource.index_valuation import (
    IndexPePoint,
    IndexValuationDataSource,
    IndexValuationDataSourceError,
    IndexValuationSnapshot,
)
from app.datasource.treasury import (
    TreasuryDataSourceError,
    TreasuryYieldDataSource,
    TreasuryYieldPoint,
)
from app.domain.models import Base
from app.errors import InvalidParamError, NoDataError
from app.repository.index_position_repo import (
    IndexValuationRepository,
    TreasuryYieldRepository,
)
from app.repository.market_cache_repo import MarketCacheRepository
from app.service.index_position_service import IndexPositionService


# --------------------------------------------------------------------------- 夹具
@pytest.fixture()
def session() -> Session:
    """内存 SQLite，按 ORM 元数据建表。"""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _pe_series(start: date, days: int, step: Decimal) -> List[IndexPePoint]:
    """构造等差 PE 序列（日期逐日递增，不校验交易日）。"""
    return [
        IndexPePoint(
            trade_date=(start + timedelta(days=i)).isoformat(),
            pe=Decimal("10") + step * i,
        )
        for i in range(days)
    ]


class FakeValuation:
    """中证估值数据源替身。"""

    name = "test:index-valuation"

    def __init__(
        self,
        pe_points: Optional[List[IndexPePoint]] = None,
        snapshots: Optional[List[IndexValuationSnapshot]] = None,
        error: bool = False,
    ) -> None:
        self.pe_points = pe_points or []
        self.snapshots = snapshots or []
        self.error = error
        self.pe_calls = 0
        self.snapshot_calls = 0

    def fetch_pe_history(self, index_code: str) -> List[IndexPePoint]:
        self.pe_calls += 1
        if self.error:
            raise IndexValuationDataSourceError("替身模拟上游不可用")
        return list(self.pe_points)

    def fetch_snapshot(self) -> List[IndexValuationSnapshot]:
        self.snapshot_calls += 1
        if self.error:
            raise IndexValuationDataSourceError("替身模拟上游不可用")
        return list(self.snapshots)


class FakeTreasury:
    """国债收益率数据源替身。"""

    name = "test:treasury"

    def __init__(
        self, points: Optional[List[TreasuryYieldPoint]] = None, error: bool = False
    ) -> None:
        self.points = points or []
        self.error = error
        self.calls = 0

    def fetch_history(self, start: date) -> List[TreasuryYieldPoint]:
        self.calls += 1
        if self.error:
            raise TreasuryDataSourceError("替身模拟上游不可用")
        return [p for p in self.points if p.trade_date >= start.isoformat()]


# --------------------------------------------------------------------------- 数据源
class TestIndexValuationDataSource:
    """中证官网两个接口的解析。"""

    def test_pe_history_reads_peg_field_and_sorts(self) -> None:
        """字段名是 ``peg``，值是滚动市盈率；返回必须按日期升序。"""
        payload = {
            "code": "200",
            "data": [
                {"tradeDate": "20261229", "indexName": "沪深300", "peg": 13.08},
                {"tradeDate": "20261225", "indexName": "沪深300", "peg": 13.05},
                {"tradeDate": "20261226", "indexName": "沪深300", "peg": "-"},
            ],
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        client = httpx.Client(transport=transport)
        source = IndexValuationDataSource(client=client)
        points = source.fetch_pe_history("000300")
        assert [p.trade_date for p in points] == ["2026-12-25", "2026-12-29"]
        assert points[-1].pe == Decimal("13.08")

    def test_pe_history_rejects_unsupported_code(self) -> None:
        """不支持的代码直接报错，不去请求上游。"""
        source = IndexValuationDataSource(client=httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(500)
        )))
        with pytest.raises(IndexValuationDataSourceError):
            source.fetch_pe_history("999999")

    def test_snapshot_maps_name_to_code(self) -> None:
        """快照按指数名归位，未支持的指数直接跳过。"""
        payload = {
            "code": "200",
            "data": {
                "tradeDate": "20261229",
                "indexValuations": [
                    {"indexName": "上证指数", "pe": 15.48, "pb": 1.34, "dp": 2.52},
                    {"indexName": "沪深300", "pe": 13.97, "pb": 1.30, "dp": 2.95},
                    {"indexName": "中证500", "pe": 23.03, "pb": 1.76, "dp": 1.85},
                ],
            },
        }
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        source = IndexValuationDataSource(client=httpx.Client(transport=transport))
        rows = source.fetch_snapshot()
        assert {r.index_code for r in rows} == {"000001", "000300", "000905"}
        hs300 = next(r for r in rows if r.index_code == "000300")
        assert hs300.trade_date == "2026-12-29"
        assert hs300.pb == Decimal("1.30")
        assert hs300.dividend_yield == Decimal("2.95")


class TestTreasuryDataSource:
    """东财国债收益率分页。"""

    def test_stops_at_start_date(self) -> None:
        """按日期倒序翻页，遇到早于起始日的记录即停，不拉全量。"""
        def handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params.get("p", "1"))
            if page == 1:
                rows = [
                    {"SOLAR_DATE": "2026-12-29 00:00:00", "EMM00166466": 1.5313},
                    {"SOLAR_DATE": "2026-12-28 00:00:00", "EMM00166466": 1.5456},
                ]
            else:
                rows = [
                    {"SOLAR_DATE": "2010-12-31 00:00:00", "EMM00166466": 3.9},
                ]
            return httpx.Response(
                200, json={"result": {"pages": 19, "data": rows}}
            )

        source = TreasuryYieldDataSource(client=httpx.Client(transport=httpx.MockTransport(handler)))
        points = source.fetch_history(date(2011, 1, 1))
        assert [p.trade_date for p in points] == ["2026-12-28", "2026-12-29"]
        assert points[-1].yield_10y == Decimal("1.5313")

    def test_empty_first_page_raises(self) -> None:
        """首屏为空视为上游异常，不返回空列表。"""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"result": {"pages": 1, "data": []}})
        )
        source = TreasuryYieldDataSource(client=httpx.Client(transport=transport))
        with pytest.raises(TreasuryDataSourceError):
            source.fetch_history(date(2011, 1, 1))


# --------------------------------------------------------------------------- 仓储
class TestRepositories:
    """两源合并写入。"""

    def test_snapshot_does_not_clear_pe(self, session: Session) -> None:
        """快照只写 PB / 股息率，不能把已有的 PE 清空。"""
        repo = IndexValuationRepository(session)
        repo.upsert_pe_history("000300", [("2026-12-29", Decimal("13.08"))])
        repo.upsert_snapshot([("000300", "2026-12-29", Decimal("1.30"), Decimal("2.95"))])
        rows = repo.load_series("000300")
        assert len(rows) == 1
        assert rows[0].pe_ttm == Decimal("13.0800")
        assert rows[0].pb == Decimal("1.3000")
        assert rows[0].dividend_yield == Decimal("2.9500")
        assert "csindex:pe" in rows[0].source and "csindex:snapshot" in rows[0].source

    def test_unchanged_rows_are_not_rewritten(self, session: Session) -> None:
        """重复回源同一份历史时，第二次不应产生写入。"""
        repo = IndexValuationRepository(session)
        points = [("2026-12-25", Decimal("13.05")), ("2026-12-29", Decimal("13.08"))]
        assert repo.upsert_pe_history("000300", points) == 2
        assert repo.upsert_pe_history("000300", points) == 0

    def test_treasury_upsert_is_idempotent(self, session: Session) -> None:
        """国债收益率重复写入只更新变化的那天。"""
        repo = TreasuryYieldRepository(session)
        assert repo.upsert_many([("2026-12-29", Decimal("1.5313"))], "src") == 1
        assert repo.upsert_many([("2026-12-29", Decimal("1.5313"))], "src") == 0
        assert repo.upsert_many([("2026-12-29", Decimal("1.6000"))], "src") == 1
        assert repo.latest().yield_10y == Decimal("1.6000")


# --------------------------------------------------------------------------- 服务
class TestIndexPositionService:
    """分位、估值带与股债利差。"""

    def _service(
        self,
        valuation: FakeValuation,
        treasury: FakeTreasury,
    ) -> IndexPositionService:
        return IndexPositionService(valuation, treasury)  # type: ignore[arg-type]

    def test_monotonic_series_puts_current_at_top_percentile(self, session: Session) -> None:
        """单调上升序列的当前值就是历史最高，分位应为 100%。"""
        points = _pe_series(date(2024, 1, 1), 800, Decimal("0.01"))
        valuation = FakeValuation(pe_points=points)
        treasury = FakeTreasury(points=[])
        data = self._service(valuation, treasury).position(session, "000300")
        full = data.windows[0]
        assert full.label == "全历史"
        assert full.percentile == "100.00"
        assert data.pe == str(points[-1].pe.quantize(Decimal("0.01")))
        assert data.meta.sampleSize == 800

    def test_windows_shrink_with_years(self, session: Session) -> None:
        """近 3 年窗口的样本数必须小于全历史。"""
        points = _pe_series(date(2012, 1, 1), 4000, Decimal("0.001"))
        valuation = FakeValuation(pe_points=points)
        data = self._service(valuation, FakeTreasury()).position(session, "000300")
        sizes = {w.label: w.sampleSize for w in data.windows}
        assert sizes["全历史"] > sizes["近 10 年"] > sizes["近 5 年"] > sizes["近 3 年"]

    def test_erp_uses_snapshot_and_treasury(self, session: Session) -> None:
        """股债利差 = 股息率 − 10 年国债收益率。"""
        points = _pe_series(date(2025, 1, 1), 300, Decimal("0.01"))
        last_day = points[-1].trade_date
        valuation = FakeValuation(
            pe_points=points,
            snapshots=[
                IndexValuationSnapshot(
                    index_code="000300",
                    trade_date=last_day,
                    pb=Decimal("1.30"),
                    dividend_yield=Decimal("2.95"),
                )
            ],
        )
        treasury = FakeTreasury(
            points=[TreasuryYieldPoint(trade_date=last_day, yield_10y=Decimal("1.5313"))]
        )
        data = self._service(valuation, treasury).position(session, "000300")
        assert data.pb == "1.30"
        assert data.dividendYield == "2.95"
        assert data.yield10y == "1.5313"
        assert data.erp == "1.42"
        assert data.meta.pbDate == last_day

    def test_missing_snapshot_reports_warning(self, session: Session) -> None:
        """没有 PB / 股息率快照时如实提示，不编造数值。"""
        points = _pe_series(date(2025, 1, 1), 100, Decimal("0.01"))
        data = self._service(FakeValuation(pe_points=points), FakeTreasury()).position(
            session, "000300"
        )
        assert data.pb is None and data.erp is None
        assert any("股息率" in w for w in data.meta.warnings)
        # 非区间模式不能出现「该区间内」字样
        assert not any("该区间内" in w for w in data.meta.warnings)

    def test_upstream_failure_falls_back_to_local(self, session: Session) -> None:
        """上游不可用但本地有序列时照常展示，并标记来自缓存。"""
        IndexValuationRepository(session).upsert_pe_history(
            "000300",
            [("2026-12-25", Decimal("13.05")), ("2026-12-29", Decimal("13.08"))],
        )
        data = self._service(FakeValuation(error=True), FakeTreasury(error=True)).position(
            session, "000300"
        )
        assert data.meta.fromCache is True
        assert data.meta.tradeDate == "2026-12-29"
        assert any("未能回源" in w for w in data.meta.warnings)

    def test_second_call_does_not_refetch(self, session: Session) -> None:
        """缓存未过期时不重复回源。"""
        points = _pe_series(date(2025, 1, 1), 100, Decimal("0.01"))
        valuation = FakeValuation(pe_points=points)
        service = self._service(valuation, FakeTreasury())
        service.position(session, "000300")
        service.position(session, "000300")
        assert valuation.pe_calls == 1

    def test_snapshot_cache_invalidated_when_index_list_changes(self, session: Session) -> None:
        """快照缓存的指数清单与当前不支持时视为失效，立即重取。"""
        points = _pe_series(date(2025, 1, 1), 100, Decimal("0.01"))
        last_day = points[-1].trade_date
        # 旧缓存只覆盖沪深300（扩容前的状态）
        MarketCacheRepository(session).put(
            "index-position:snapshot",
            {"tradeDate": last_day, "codes": ["000300"]},
        )
        valuation = FakeValuation(
            pe_points=points,
            snapshots=[
                IndexValuationSnapshot(
                    index_code="000001",
                    trade_date=last_day,
                    pb=Decimal("1.34"),
                    dividend_yield=Decimal("2.52"),
                )
            ],
        )
        service = self._service(valuation, FakeTreasury())
        data = service.position(session, "000001")
        assert valuation.snapshot_calls == 1
        assert data.pb == "1.34"
        # 重取后写入的清单与当前一致，下一次不再回源
        service.position(session, "000001")
        assert valuation.snapshot_calls == 1

    def test_unsupported_code_raises(self, session: Session) -> None:
        """不支持的指数代码直接 400。"""
        with pytest.raises(InvalidParamError):
            self._service(FakeValuation(), FakeTreasury()).position(session, "999999")

    def test_no_data_raises(self, session: Session) -> None:
        """本地空、上游也取不到时报 404，不返回空壳结果。"""
        with pytest.raises(NoDataError):
            self._service(FakeValuation(error=True), FakeTreasury(error=True)).position(
                session, "000300"
            )

    # ------------------------------------------------------------------ 自选区间
    def test_range_adds_custom_window_and_filters_points(self, session: Session) -> None:
        """自选区间要额外给出「自选区间」窗口，图表只保留区间内的点。"""
        points = _pe_series(date(2020, 1, 1), 1200, Decimal("0.01"))
        service = self._service(FakeValuation(pe_points=points), FakeTreasury())
        data = service.position(session, "000300", "2021-01-01", "2021-12-31")
        labels = [w.label for w in data.windows]
        assert labels[-1] == "自选区间"
        custom = data.windows[-1]
        assert custom.sampleSize == len(
            [p for p in points if "2021-01-01" <= p.trade_date <= "2021-12-31"]
        )
        assert all("2021-01-01" <= p.date <= "2021-12-31" for p in data.points)
        assert data.meta.rangeStart == "2021-01-01"
        assert data.meta.rangeEnd == "2021-12-31"

    def test_range_anchors_on_range_end(self, session: Session) -> None:
        """区间模式下当前值取区间末交易日，并提示不是最新交易日。"""
        points = _pe_series(date(2020, 1, 1), 1200, Decimal("0.01"))
        service = self._service(FakeValuation(pe_points=points), FakeTreasury())
        data = service.position(session, "000300", None, "2021-06-30")
        last_in_range = [p for p in points if p.trade_date <= "2021-06-30"][-1]
        assert data.meta.tradeDate == last_in_range.trade_date
        assert data.pe == str(last_in_range.pe.quantize(Decimal("0.01")))
        assert any("区间末交易日" in w for w in data.meta.warnings)

    def test_range_without_data_raises(self, session: Session) -> None:
        """区间内没有任何 PE 数据时报 400，不返回空壳。"""
        points = _pe_series(date(2024, 1, 1), 100, Decimal("0.01"))
        service = self._service(FakeValuation(pe_points=points), FakeTreasury())
        with pytest.raises(InvalidParamError):
            service.position(session, "000300", "2010-01-01", "2010-12-31")

    def test_reversed_range_raises(self, session: Session) -> None:
        """起始晚于结束直接 400。"""
        points = _pe_series(date(2024, 1, 1), 100, Decimal("0.01"))
        service = self._service(FakeValuation(pe_points=points), FakeTreasury())
        with pytest.raises(InvalidParamError):
            service.position(session, "000300", "2025-01-01", "2024-01-01")

    def test_all_supported_indexes_are_accepted(self, session: Session) -> None:
        """五个已支持指数都能出结果（上游序列由替身提供）。"""
        points = _pe_series(date(2024, 1, 1), 200, Decimal("0.01"))
        service = self._service(FakeValuation(pe_points=points), FakeTreasury())
        for code in ("000300", "000905", "000906", "000001", "000688"):
            assert service.position(session, code).code == code
