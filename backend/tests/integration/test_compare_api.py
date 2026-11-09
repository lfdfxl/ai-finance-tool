"""基金对比接口集成测试（离线：注入 fake 数据源）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import List, Optional, Tuple

from fastapi.testclient import TestClient

from app.datasource.fund import FundCatalogEntry, FundNavHistory, FundProfileRaw
from app.datasource.index import IndexNavRow

NavTuple = Tuple[datetime, Optional[Decimal], Optional[Decimal], Optional[Decimal], Optional[Decimal]]


def _weekdays(n: int) -> List[datetime]:
    # 生成截止到「约两周前」的 n 个工作日，确保 years=1 的查询区间有净值数据
    cur = datetime.now() - timedelta(days=14)
    out: List[datetime] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur)
        cur -= timedelta(days=1)
    return list(reversed(out))


DAYS = _weekdays(300)


class FakeFundProvider:
    def available(self) -> bool:
        return True

    def fetch_catalog(self):
        return [
            FundCatalogEntry("110022", "YFDXF", "测试消费基金", "股票型", "CESHIJIJIN"),
            FundCatalogEntry("012708", "DFH", "测试红利低波", "指数型-股票", "HONGLIDIBO"),
            FundCatalogEntry("000001", "HXCZ", "测试成长", "混合型-灵活", "CHENGZHANG"),
        ]

    def search(self, keyword, limit=10, category=None):
        items, _ = self.search_detail(keyword, limit, category)
        return items

    def search_detail(self, keyword, limit=10, category=None):
        all_items = self.fetch_catalog()
        hits = [e for e in all_items if keyword in e.code or keyword in e.name]
        return hits[:limit], len(hits)

    def fetch_nav_history(self, code: str) -> FundNavHistory:
        rows: List[NavTuple] = []
        growth = Decimal("0.0005") if code == "012708" else Decimal("0.0008")
        for i, day in enumerate(DAYS):
            v = (Decimal("1.0000") + growth * i).quantize(Decimal("0.0001"))
            rows.append((day, v, v, v, Decimal("0.0300")))
        return FundNavHistory(name=code, rows=rows, warnings=[])

    def fetch_profile(self, code) -> FundProfileRaw:
        raise NotImplementedError

    def close(self) -> None:
        pass


class FakeIndexProvider:
    def available(self) -> bool:
        return True

    def fetch_history(self, code: str, *, force: bool = False) -> List[IndexNavRow]:
        return [
            IndexNavRow(trade_date=d, close=Decimal("3000") + Decimal("1") * i)
            for i, d in enumerate(DAYS)
        ]

    def close(self) -> None:
        pass


def _inject(client: TestClient) -> None:
    from app.service.compare_service import FundCompareService
    from app.service.fund_service import FundService

    provider = FakeFundProvider()
    client.app.state.container.compare_service = FundCompareService(
        FundService(provider), FakeIndexProvider()
    )


class TestCompareApi:
    def test_two_funds_with_benchmark(self, client: TestClient) -> None:
        _inject(client)
        r = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "012708"], "years": 1, "benchmark": "HS300"},
        )
        assert r.status_code == 200, r.text[:500]
        d = r.json()["data"]
        # 2 只基金 + 1 条基准
        assert len(d["series"]) == 3
        assert len(d["metrics"]) == 2
        assert d["meta"]["commonDays"] > 0
        assert set(d["correlation"]) == {"110022", "012708"}
        assert d["correlation"]["110022"][0] == "1.0000"
        for s in d["series"]:
            assert s["points"][0]["value"] == "0.00", "必须归一化到 0% 起点"
        assert "不构成投资建议" in d["disclaimer"]

    def test_benchmark_can_be_disabled(self, client: TestClient) -> None:
        _inject(client)
        r = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "012708"], "years": 1, "benchmark": "NONE"},
        )
        assert r.status_code == 200
        assert len(r.json()["data"]["series"]) == 2

    def test_stage_returns_keys(self, client: TestClient) -> None:
        _inject(client)
        d = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "012708"], "years": 1, "benchmark": "NONE"},
        ).json()["data"]
        assert set(d["metrics"][0]["stage"]) == {"1m", "3m", "6m", "1y", "3y"}

    def test_less_than_two_funds_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.post("/api/v1/funds/compare", json={"codes": ["110022"], "years": 1})
        assert r.status_code in (400, 422)

    def test_more_than_four_funds_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "012708", "000001", "000002", "000003"], "years": 1},
        )
        assert r.status_code in (400, 422)

    def test_duplicate_codes_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "110022"], "years": 1},
        )
        assert r.status_code in (400, 422)

    def test_invalid_code_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.post(
            "/api/v1/funds/compare",
            json={"codes": ["110022", "ABC"], "years": 1},
        )
        assert r.status_code in (400, 422)
