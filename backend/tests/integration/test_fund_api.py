"""基金接口集成测试（离线：注入 FakeFundProvider，不访问真实网络）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import List, Optional, Tuple

from fastapi.testclient import TestClient

from app.datasource.fund import FundCatalogEntry, FundNavHistory, FundProfileRaw
from app.service.fund_service import FundService

NavTuple = Tuple[datetime, Optional[Decimal], Optional[Decimal], Optional[Decimal], Optional[Decimal]]


def _build_rows(days: int = 700, end: datetime = datetime(2026, 11, 6)) -> List[NavTuple]:
    """构造一段单调上行的净值序列，末值 3.0050。"""
    rows: List[NavTuple] = []
    # days-1 才对：i 从 0 到 days-1，最后一天要正好落在 end 上。
    # 差一天会让「末端新鲜度」判旧，进而每次都重复回源（缺陷 #14 的同类表现）。
    start = end - timedelta(days=days - 1)
    for i in range(days):
        d = start + timedelta(days=i)
        v = Decimal("1.0000") + (Decimal("2.0050") * Decimal(i) / Decimal(days - 1))
        v = v.quantize(Decimal("0.0001"))
        rows.append((d, v, v, v, Decimal("0.0700")))
    return rows


class FakeFundProvider:
    """只实现 FundService 用到的四个成员。"""

    def __init__(self, rows: Optional[List[NavTuple]] = None) -> None:
        self.rows = rows if rows is not None else _build_rows()
        self.history_calls = 0
        self.catalog_calls = 0

    def available(self) -> bool:
        return True

    def fetch_catalog(self):
        self.catalog_calls += 1
        return [
            FundCatalogEntry("110022", "YFDXF", "测试基金", "股票型", "CESHIJIJIN"),
            FundCatalogEntry("512890", "HLDBS", "红利低波ETF", "指数型-股票", "HONGLIDIBOETF"),
            FundCatalogEntry("000001", "HXCZ", "华夏成长", "混合型-灵活", "HUAXIACHENGZHANG"),
        ]

    def search(self, keyword: str, limit: int = 10, category=None):
        items, _ = self.search_detail(keyword, limit, category)
        return items

    def search_detail(self, keyword: str, limit: int = 10, category=None):
        from app.domain.fund_category import filter_entries

        all_items = self.fetch_catalog()
        if category and category != "ALL":
            all_items = filter_entries(all_items, category)
        hits = [e for e in all_items if keyword in e.code or keyword in e.name]
        return hits[:limit], len(hits)

    def fetch_nav_history(self, code: str) -> FundNavHistory:
        self.history_calls += 1
        return FundNavHistory(name="测试基金", rows=list(self.rows), warnings=[])

    def fetch_profile(self, code: str) -> FundProfileRaw:
        """档案卡 fake：给一组固定值，便于断言字段映射。"""
        return FundProfileRaw(
            name="测试基金", category="股票型",
            inception_date="2010-08-20", latest_nav_date="2026-11-06",
            unit_nav="3.0050", cumulative_nav="3.0050", daily_growth="-2.27",
            return_1m="7.71", return_3m="2.66", return_6m="-3.03", return_1y="-15.68",
            fund_scale="101.09", scale_as_of="2026-09-30",
            manager="萧楠", manager_star="4", manager_work_time="14年又44天",
            manager_fund_size="175.06亿(4只基金)",
            original_fee="1.50", current_fee="0.15", min_purchase="10",
            stock_ratio="90.45", bond_ratio="2.04", cash_ratio="6.59",
            institution_ratio="2.67", personal_ratio="97.33",
            performance_score="73.75",
            top_holdings=["600519", "000333", "002594"],
            warnings=[],
        )

    def close(self) -> None:
        pass


def _inject(client: TestClient, rows: Optional[List[NavTuple]] = None) -> FakeFundProvider:
    fake = FakeFundProvider(rows)
    client.app.state.container.fund_service = FundService(fake)
    return fake


def _chart(client: TestClient, **overrides):
    params = {
        "start": "2025-11-06",
        "end": "2026-11-06",
        "navType": "CUMULATIVE",
        "highPercentile": 0.8,
        "lowPercentile": 0.2,
    }
    params.update(overrides)
    return client.get("/api/v1/funds/110022/nav-chart", params=params)


class TestFundSearchApi:
    def test_search_returns_items(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/search", params={"q": "110022", "limit": 10})
        assert r.status_code == 200
        body = r.json()
        assert body["code"] == "OK"
        assert body["data"]["total"] == 1
        assert body["data"]["items"][0]["name"] == "测试基金"

    def test_search_empty_keyword_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/search", params={"q": " "})
        assert r.status_code in (400, 422)

    def test_categories_tree(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/categories")
        assert r.status_code == 200
        groups = r.json()["data"]["groups"]
        assert groups and groups[0]["group"] == "资产类型"
        keys = {item["key"] for g in groups for item in g["items"]}
        assert {"ALL", "STOCK", "BOND", "INDEX", "ETF"} <= keys

    def test_search_filtered_by_category(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/search", params={"q": "测试", "category": "BOND"})
        assert r.status_code == 200
        assert r.json()["data"]["total"] == 0, "债券型分类下不该有股票型基金"

    def test_search_all_categories(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/search", params={"q": "红利", "category": "ALL"})
        assert r.json()["data"]["total"] == 1

    def test_search_history_record_and_list(self, client: TestClient) -> None:
        _inject(client)
        payload = {"clientId": "cid-test", "code": "110022", "name": "测试基金", "category": "股票型"}
        assert client.post("/api/v1/funds/search-history", json=payload).status_code == 200
        # 同一只基金重复搜索只保留一条
        client.post("/api/v1/funds/search-history", json=payload)
        r = client.get("/api/v1/funds/search-history", params={"clientId": "cid-test"})
        items = r.json()["data"]["items"]
        assert len(items) == 1
        assert items[0]["code"] == "110022"

    def test_search_history_is_scoped_by_client(self, client: TestClient) -> None:
        _inject(client)
        client.post(
            "/api/v1/funds/search-history",
            json={"clientId": "cid-a", "code": "110022", "name": "测试基金", "category": ""},
        )
        r = client.get("/api/v1/funds/search-history", params={"clientId": "cid-b"})
        assert r.json()["data"]["items"] == []

    def test_search_history_delete_single(self, client: TestClient) -> None:
        _inject(client)
        for code in ("110022", "161725"):
            client.post(
                "/api/v1/funds/search-history",
                json={"clientId": "cid-del", "code": code, "name": "基金" + code, "category": ""},
            )

        data = client.delete(
            "/api/v1/funds/search-history",
            params={"clientId": "cid-del", "code": "110022"},
        ).json()["data"]
        assert data["deleted"] == 1

        left = client.get("/api/v1/funds/search-history", params={"clientId": "cid-del"}).json()["data"]["items"]
        assert [i["code"] for i in left] == ["161725"]

        # 幂等：重复删除返回 0，不报错
        again = client.delete(
            "/api/v1/funds/search-history",
            params={"clientId": "cid-del", "code": "110022"},
        ).json()["data"]
        assert again["deleted"] == 0


class TestFundNavChartApi:
    def test_chart_shape(self, client: TestClient) -> None:
        fake = _inject(client)
        r = _chart(client)
        assert r.status_code == 200, r.text[:400]
        d = r.json()["data"]
        assert d["fund"]["code"] == "110022"
        assert d["fund"]["name"] == "测试基金"
        assert len(d["points"]) > 0
        assert all(k in d["points"][0] for k in ("date", "unit", "cumulative", "adjusted", "ma120", "ma250"))
        assert d["bands"]["sampleSize"] == len(d["points"])
        assert d["position"]["zone"] in ("LOW", "MID", "HIGH", "UNKNOWN")
        assert d["meta"]["navType"] == "CUMULATIVE"
        assert d["meta"]["dataDate"] == "2026-11-06"
        assert "不是基本面估值" in d["disclaimer"]
        assert fake.history_calls == 1, "首次查询应回源一次"

    def test_second_query_hits_cache(self, client: TestClient) -> None:
        fake = _inject(client)
        first = _chart(client).json()["data"]
        second = _chart(client).json()["data"]
        assert first["meta"]["fromCache"] is False
        assert second["meta"]["fromCache"] is True
        assert fake.history_calls == 1, "末端新鲜时必须复用缓存"

    def test_widening_range_is_not_truncated(self, client: TestClient) -> None:
        """缺陷 #14 的同类陷阱：先查 1 年再查 5 年，起点不能被静默截断。"""
        fake = _inject(client)
        narrow = _chart(client).json()["data"]
        wide = _chart(client, start="2021-11-06").json()["data"]
        assert narrow["points"][0]["date"] > wide["points"][0]["date"]
        assert wide["meta"]["fromCache"] is True, "一次拿全历史后，扩大区间不应重复回源"
        assert fake.history_calls == 1

    def test_switching_nav_type_recomputes_bands(self, client: TestClient) -> None:
        fake = _inject(client)
        base = _chart(client).json()["data"]
        switched = _chart(client, navType="UNIT").json()["data"]
        assert switched["meta"]["navType"] == "UNIT"
        assert switched["meta"]["navTypeLabel"] == "单位净值"
        assert fake.history_calls == 1, "切换口径只重算指标，不应重新回源"
        # 本 fake 的三种口径数值相同，所以分位线相同；但字段与口径标记必须同步。
        assert switched["bands"]["high"] == base["bands"]["high"]

    def test_invalid_code_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = client.get(
            "/api/v1/funds/ABC/nav-chart", params={"start": "2025-11-06", "end": "2026-11-06"}
        )
        assert r.status_code == 400

    def test_reversed_range_rejected(self, client: TestClient) -> None:
        _inject(client)
        r = _chart(client, start="2026-11-06", end="2025-11-06")
        assert r.status_code == 400

    def test_no_nav_data_returns_business_error(self, client: TestClient) -> None:
        _inject(client, rows=[])
        r = _chart(client)
        body = r.json()
        assert body["code"] == "NO_DATA"


class TestFundProfileApi:
    def test_profile_contains_basic_information(self, client: TestClient) -> None:
        _inject(client)
        r = client.get("/api/v1/funds/110022/profile")
        assert r.status_code == 200, r.text[:400]
        d = r.json()["data"]
        assert d["name"] == "测试基金"
        assert d["category"] == "股票型"
        assert d["inceptionDate"] == "2010-08-20"
        assert d["unitNav"] == "3.0050"
        assert d["return1y"] == "-15.68"
        assert d["fundScale"] == "101.09"
        assert d["manager"] == "萧楠"
        assert d["currentFee"] == "0.15"
        assert d["stockRatio"] == "90.45"
        assert d["topHoldings"] == ["600519", "000333", "002594"]
        assert d["fromCache"] is False
        assert "以基金公司公告为准" in d["disclaimer"]

    def test_second_call_hits_cache(self, client: TestClient) -> None:
        _inject(client)
        client.get("/api/v1/funds/110022/profile")
        d = client.get("/api/v1/funds/110022/profile").json()["data"]
        assert d["fromCache"] is True, "24 小时内不应重复下载 568KB 概况页"

    def test_invalid_code_rejected(self, client: TestClient) -> None:
        r = client.get("/api/v1/funds/ABC/profile")
        assert r.status_code == 400
