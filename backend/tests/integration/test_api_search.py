"""搜索接口集成测试。

用途: 验证 /api/v1/stocks/search 的参数校验、市场过滤、降级与响应信封。
模块: tests.integration.test_api_search
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import FakeProvider, unwrap
from app.datasource.base import StockHit
from app.domain.enums import Market


def _hits() -> list[StockHit]:
    """构造一组跨市场候选。"""
    return [
        StockHit(market=Market.A_SHARE, code="600519", name="贵州茅台", pinyin="GZMT", currency="CNY", source="fake"),
        StockHit(market=Market.A_SHARE, code="600036", name="招商银行", pinyin="ZSYH", currency="CNY", source="fake"),
        StockHit(market=Market.HK, code="00700", name="腾讯控股", pinyin="TXKG", currency="HKD", source="fake"),
    ]


class TestSearchEndpoint:
    """搜索接口行为。"""

    def test_pinyin_search(self, client: TestClient) -> None:
        """拼音首字母可命中（示例数据源）。"""
        data = unwrap(client.get("/api/v1/stocks/search", params={"q": "ZSYH", "market": "ALL", "limit": 10}))
        assert data["total"] >= 1
        assert any(i["code"] == "600036" for i in data["items"])

    def test_chinese_name_search(self, client: TestClient) -> None:
        """中文名称可命中。"""
        data = unwrap(client.get("/api/v1/stocks/search", params={"q": "腾讯", "market": "ALL"}))
        assert data["items"][0]["market"] == "HK"
        assert data["items"][0]["code"] == "00700"

    def test_market_filter_returns_only_hk(self, client_factory) -> None:
        """market=HK 时只返回港股。"""
        with client_factory([FakeProvider(hits=_hits())]) as c:
            data = unwrap(c.get("/api/v1/stocks/search", params={"q": "0", "market": "HK", "limit": 10}))
            assert data["items"], "应至少命中港股"
            assert all(i["market"] == "HK" for i in data["items"])

    def test_market_filter_returns_only_a_share(self, client_factory) -> None:
        """market=A_SHARE 时只返回 A 股。"""
        with client_factory([FakeProvider(hits=_hits())]) as c:
            data = unwrap(c.get("/api/v1/stocks/search", params={"q": "6", "market": "A_SHARE", "limit": 10}))
            assert data["items"], "应至少命中 A 股"
            assert all(i["market"] == "A_SHARE" for i in data["items"])

    def test_response_envelope(self, client: TestClient) -> None:
        """响应必须是统一信封且带 requestId。"""
        body = client.get("/api/v1/stocks/search", params={"q": "600036"}).json()
        assert set(body.keys()) == {"code", "message", "data", "requestId"}
        assert body["code"] == "OK"
        assert body["requestId"]

    def test_request_id_header_roundtrip(self, client: TestClient) -> None:
        """请求头传入的 X-Request-Id 应被回写。"""
        resp = client.get("/api/v1/stocks/search", params={"q": "600036"}, headers={"X-Request-Id": "rid-abc-123"})
        assert resp.headers.get("X-Request-Id") == "rid-abc-123"
        assert resp.json()["requestId"] == "rid-abc-123"

    def test_missing_q_returns_invalid_param(self, client: TestClient) -> None:
        """缺少 q 返回 400 INVALID_PARAM。"""
        resp = client.get("/api/v1/stocks/search")
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_PARAM"

    def test_illegal_q_returns_invalid_param(self, client: TestClient) -> None:
        """含注入字符的 q 被拒绝。"""
        resp = client.get("/api/v1/stocks/search", params={"q": "x'; DROP TABLE stocks;--"})
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_PARAM"

    def test_limit_bounds(self, client: TestClient) -> None:
        """limit 越界返回 400。"""
        assert client.get("/api/v1/stocks/search", params={"q": "600036", "limit": 0}).status_code == 400
        assert client.get("/api/v1/stocks/search", params={"q": "600036", "limit": 99}).status_code == 400

    def test_no_match_returns_empty_with_hint(self, client: TestClient) -> None:
        """无命中时返回空列表并附带提示。"""
        data = unwrap(client.get("/api/v1/stocks/search", params={"q": "ZZZZZZZ"}))
        assert data["items"] == []
        assert data["total"] == 0
        assert data["warnings"]

    def test_falls_back_to_local_cache_when_provider_down(self, client_factory) -> None:
        """上游不可用时用本地缓存兜底。"""
        # 先用可用 provider 搜索，把标的写入 stocks
        with client_factory([FakeProvider(hits=_hits())]) as c:
            unwrap(c.get("/api/v1/stocks/search", params={"q": "招商"}))
            unwrap(c.get("/api/v1/stocks/search", params={"q": "腾讯"}))
            # 然后换成不可用 provider，同一数据库
            with client_factory([FakeProvider(hits=_hits(), available_=False)]) as c2:
                data = unwrap(c2.get("/api/v1/stocks/search", params={"q": "招商"}))
                assert any(i["source"] == "local-cache" for i in data["items"])

    def test_meta_endpoint_exposes_enums(self, client: TestClient) -> None:
        """/meta 返回前端所需枚举与免责声明，避免前端硬编码。"""
        data = unwrap(client.get("/api/v1/meta"))
        assert [m["value"] for m in data["markets"]] == ["ALL", "A_SHARE", "HK"]
        assert data["quickRanges"] == [1, 2, 3, 4, 5, 7, 10]
        assert data["defaults"]["adjust"] == "QFQ"
        assert data["defaults"]["highPercentile"] == "0.8"
        assert data["disclaimer"]

    def test_health_reports_database_up(self, client: TestClient) -> None:
        """健康检查应报告数据库可用。"""
        data = unwrap(client.get("/api/v1/health"))
        assert data["status"] == "ok"
        assert data["database"] == "up"
        assert data["providers"]

    def test_unknown_path_returns_envelope(self, client: TestClient) -> None:
        """未知路径也返回统一信封。"""
        resp = client.get("/api/v1/does-not-exist")
        assert resp.status_code == 404
        assert "code" in resp.json()
