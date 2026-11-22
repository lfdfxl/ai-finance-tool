"""搜索历史接口集成测试。

用途: 验证匿名历史的去重、裁剪、倒序读取与隐私边界。
模块: tests.integration.test_api_history
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import TEST_CLIENT_ID, unwrap


def _post(client: TestClient, code: str, name: str, market: str = "A_SHARE", client_id: str = TEST_CLIENT_ID):
    """写入一条搜索历史。"""
    return client.post("/api/v1/search-history", json={
        "clientId": client_id, "market": market, "code": code, "name": name,
    })


class TestSearchHistory:
    """搜索历史读写。"""

    def test_write_and_read(self, client: TestClient) -> None:
        """写入后能读到。"""
        data = unwrap(_post(client, "600519", "贵州茅台"))
        assert data["code"] == "600519"

        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID, "limit": 5}))
        assert got["total"] == 1
        assert got["items"][0]["code"] == "600519"

    def test_dedup_same_stock(self, client: TestClient) -> None:
        """重复搜索同一标的只保留一条。"""
        for _ in range(5):
            _post(client, "600036", "招商银行")
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID, "limit": 5}))
        assert got["total"] == 1

    def test_dedup_is_per_client(self, client: TestClient) -> None:
        """不同 clientId 各自独立计数。"""
        _post(client, "600036", "招商银行", client_id="client-aaaaaaaa")
        _post(client, "600036", "招商银行", client_id="client-bbbbbbbb")
        a = unwrap(client.get("/api/v1/search-history", params={"clientId": "client-aaaaaaaa"}))
        b = unwrap(client.get("/api/v1/search-history", params={"clientId": "client-bbbbbbbb"}))
        assert a["total"] == 1 and b["total"] == 1

    def test_dedup_is_per_market(self, client: TestClient) -> None:
        """A 股与港股的相同数字代码互不覆盖。"""
        _post(client, "00001", "长和", market="HK")
        _post(client, "000001", "平安银行", market="A_SHARE")
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID, "limit": 10}))
        assert got["total"] == 2

    def test_order_is_desc(self, client: TestClient) -> None:
        """按搜索时间倒序返回。"""
        _post(client, "600519", "贵州茅台")
        _post(client, "600036", "招商银行")
        _post(client, "000001", "平安银行")
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID, "limit": 5}))
        assert [i["code"] for i in got["items"]] == ["000001", "600036", "600519"]

    def test_limit_five_by_default(self, client: TestClient) -> None:
        """默认只展示最近 5 条。"""
        for i, code in enumerate(["600519", "600036", "000001", "000002", "600000", "601318"]):
            _post(client, code, f"股票{i}")
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID}))
        assert len(got["items"]) == 5
        assert got["total"] == 6

    def test_trim_to_limit(self, client: TestClient) -> None:
        """服务端只保留最近 24 条，超出部分被裁剪（前端 3 行 x 8 列正好铺满）。"""
        codes = ["6%05d" % i for i in range(1, 31)]   # 30 个不同的 A 股代码
        for c in codes:
            _post(client, c, "标的" + c)
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID, "limit": 24}))
        assert got["limit"] == 24
        assert got["total"] == 24, "应被裁剪到 24 条"
        # 最新的应在最前，最旧的 6 个应已消失
        assert got["items"][0]["code"] == codes[-1]
        assert codes[0] not in {i["code"] for i in got["items"]}

    def test_empty_history_returns_empty(self, client: TestClient) -> None:
        """新 clientId 返回空历史而非报错。"""
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": "brand-new-client"}))
        assert got["items"] == []
        assert got["total"] == 0

    def test_rejects_short_client_id(self, client: TestClient) -> None:
        """过短 clientId 被拒绝。"""
        resp = client.get("/api/v1/search-history", params={"clientId": "abc"})
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_PARAM"

    def test_rejects_bad_code_length(self, client: TestClient) -> None:
        """港股用 6 位代码被拒绝。"""
        resp = _post(client, "600519", "错误标的", market="HK")
        assert resp.status_code == 400
        assert resp.json()["code"] == "INVALID_PARAM"

    def test_rejects_illegal_characters(self, client: TestClient) -> None:
        """clientId 含非法字符被拒绝。"""
        resp = client.post("/api/v1/search-history", json={
            "clientId": "bad id!!", "market": "A_SHARE", "code": "600519", "name": "X",
        })
        assert resp.status_code == 400

    def test_history_items_carry_utc_timestamp(self, client: TestClient) -> None:
        """历史条目带 ISO8601 时间戳。"""
        _post(client, "600519", "贵州茅台")
        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID}))
        assert "searchedAt" in got["items"][0]
        assert got["items"][0]["searchedAt"]

    def test_delete_single_item(self, client: TestClient) -> None:
        """按 (clientId, market, code) 精确删除一条，其它记录不受影响。"""
        _post(client, "600519", "贵州茅台")
        _post(client, "600036", "招商银行")

        data = unwrap(client.delete("/api/v1/search-history", params={
            "clientId": TEST_CLIENT_ID, "market": "A_SHARE", "code": "600519",
        }))
        assert data["deleted"] == 1

        got = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID}))
        codes = [i["code"] for i in got["items"]]
        assert codes == ["600036"]
        assert got["total"] == 1

    def test_delete_is_idempotent(self, client: TestClient) -> None:
        """删除不存在的记录返回 deleted=0，不报错。"""
        data = unwrap(client.delete("/api/v1/search-history", params={
            "clientId": TEST_CLIENT_ID, "market": "A_SHARE", "code": "000001",
        }))
        assert data["deleted"] == 0

    def test_delete_is_scoped_by_client(self, client: TestClient) -> None:
        """只能删自己身份下的记录，动不了别人的同名标的。"""
        _post(client, "600519", "贵州茅台", client_id="client-aaaaaaaa")
        _post(client, "600519", "贵州茅台", client_id=TEST_CLIENT_ID)

        unwrap(client.delete("/api/v1/search-history", params={
            "clientId": TEST_CLIENT_ID, "market": "A_SHARE", "code": "600519",
        }))

        other = unwrap(client.get("/api/v1/search-history", params={"clientId": "client-aaaaaaaa"}))
        assert len(other["items"]) == 1
        mine = unwrap(client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID}))
        assert mine["items"] == []

    def test_no_pii_returned(self, client: TestClient) -> None:
        """响应中不包含除匿名 clientId 外的任何可识别信息。"""
        _post(client, "600519", "贵州茅台")
        body = client.get("/api/v1/search-history", params={"clientId": TEST_CLIENT_ID}).json()
        serialized = str(body)
        for forbidden in ("ip", "userAgent", "password", "token", "idCard", "bankCard"):
            assert forbidden not in serialized
