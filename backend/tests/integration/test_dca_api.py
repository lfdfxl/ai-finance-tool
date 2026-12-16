"""模拟定投接口集成测试（离线：注入 fake 数据源）。"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import List, Optional, Tuple

from fastapi.testclient import TestClient

from app.datasource.fund import FundCatalogEntry, FundEventsHistory, FundNavHistory, FundProfileRaw
from app.datasource.index import IndexNavRow
from app.service.dca_service import DcaService
from app.service.fund_service import FundService

NavTuple = Tuple[datetime, Optional[Decimal], Optional[Decimal], Optional[Decimal], Optional[Decimal]]


def _weekdays(n: int, start: datetime = datetime(2019, 1, 1)) -> List[datetime]:
    out, cur = [], start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


DAYS = _weekdays(1200)


class FakeFundProvider:
    def __init__(self) -> None:
        self.history_calls = 0

    def available(self) -> bool:
        return True

    def fetch_catalog(self):
        return [FundCatalogEntry("110022", "YFDXF", "测试基金", "股票型", "CESHIJIJIN")]

    def search(self, keyword, limit=10):
        return []

    def search_detail(self, keyword, limit=10):
        return [], 0

    def fetch_nav_history(self, code: str) -> FundNavHistory:
        self.history_calls += 1
        rows: List[NavTuple] = []
        for i, day in enumerate(DAYS):
            v = (Decimal("1.0000") + Decimal("0.0003") * i).quantize(Decimal("0.0001"))
            rows.append((day, v, v, v, Decimal("0.0300")))
        return FundNavHistory(name="测试基金", rows=rows, warnings=[])

    def fetch_events(self, code) -> FundEventsHistory:
        return FundEventsHistory(events=[], warnings=[])

    def fetch_profile(self, code) -> FundProfileRaw:
        raise NotImplementedError

    def close(self) -> None:
        pass


class FakeIndexProvider:
    def __init__(self) -> None:
        self.calls = 0

    def available(self) -> bool:
        return True

    def fetch_history(self, code: str, *, force: bool = False) -> List[IndexNavRow]:
        self.calls += 1
        # 指数缓慢上行 + 周期性波动，让均线偏离能跨档位
        out = []
        for i, day in enumerate(DAYS):
            wave = Decimal("120") * Decimal(str((i % 60) / 60.0))
            close = (Decimal("3000") + Decimal("0.4") * i + wave).quantize(Decimal("0.0001"))
            out.append(IndexNavRow(trade_date=day, close=close))
        return out

    def close(self) -> None:
        pass


def _inject(client: TestClient) -> Tuple[FakeFundProvider, FakeIndexProvider]:
    fund_provider, index_provider = FakeFundProvider(), FakeIndexProvider()
    client.app.state.container.dca_service = DcaService(
        FundService(fund_provider), index_provider
    )
    return fund_provider, index_provider


def _body(**overrides):
    data = {
        "start": "2021-01-01",
        "end": DAYS[-1].date().isoformat(),
        "robust": True,
        "plans": [
            {"id": "daily", "frequency": "DAILY", "strategy": "FIXED", "baseAmount": 100},
            {"id": "weekly", "frequency": "WEEKLY", "weekday": 2, "strategy": "FIXED", "baseAmount": 500},
            {"id": "monthly", "frequency": "MONTHLY", "dayOfMonth": 5, "strategy": "FIXED", "baseAmount": 2000},
            {"id": "smart", "frequency": "MONTHLY", "dayOfMonth": 5, "strategy": "MA_INDEX",
             "indexCode": "HS300", "maWindow": 250, "baseAmount": 2000},
        ],
    }
    data.update(overrides)
    return data


class TestDcaApi:
    def test_four_plans_backtest(self, client: TestClient) -> None:
        fund_provider, index_provider = _inject(client)
        r = client.post("/api/v1/funds/110022/dca-backtest", json=_body())
        assert r.status_code == 200, r.text[:500]
        d = r.json()["data"]
        assert len(d["plans"]) == 4
        assert d["meta"]["tradeDays"] == len(DAYS)
        assert d["meta"]["indexSource"] == "eastmoney:index-kline"
        for p in d["plans"]:
            assert p["contributions"] > 0
            assert p["curve"], "曲线不应为空"
            assert p["annualized"] is not None
        assert set(d["robust"]) == {"daily", "weekly", "monthly", "smart"}
        assert "不构成投资建议" in d["comparison"]["note"]
        assert fund_provider.history_calls >= 1
        assert index_provider.calls >= 1

    def test_smart_plan_varies_deduction(self, client: TestClient) -> None:
        _inject(client)
        r = client.post("/api/v1/funds/110022/dca-backtest", json=_body())
        smart = next(p for p in r.json()["data"]["plans"] if p["id"] == "smart")
        assert smart["minAmount"] != smart["maxAmount"], "慧定投每期金额应随行情浮动"

    def test_comparison_best_is_one_of_plans(self, client: TestClient) -> None:
        _inject(client)
        d = client.post("/api/v1/funds/110022/dca-backtest", json=_body()).json()["data"]
        ids = {p["id"] for p in d["plans"]}
        assert d["comparison"]["bestPlanId"] in ids

    def test_invalid_code_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.post("/api/v1/funds/ABC/dca-backtest", json=_body())
        assert r.status_code == 400

    def test_duplicate_plan_ids_rejected(self, client: TestClient) -> None:
        _inject(client)
        body = _body()
        body["plans"][1]["id"] = "daily"
        r = client.post("/api/v1/funds/110022/dca-backtest", json=body)
        assert r.status_code in (400, 422)

    def test_reversed_range_rejected(self, client: TestClient) -> None:
        _inject(client)
        body = _body(start="2026-01-01", end="2020-01-01")
        r = client.post("/api/v1/funds/110022/dca-backtest", json=body)
        assert r.status_code in (400, 422)

    def test_too_many_plans_rejected(self, client: TestClient) -> None:
        _inject(client)
        body = _body()
        body["plans"] = body["plans"] * 2
        r = client.post("/api/v1/funds/110022/dca-backtest", json=body)
        assert r.status_code in (400, 422)
