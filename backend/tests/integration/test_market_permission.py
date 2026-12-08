"""大盘数据模块的权限同步：模块清单、功能开关、接口 403 兜底。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
from fastapi.testclient import TestClient

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


def _auth(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text[:200]
    return {"Authorization": "Bearer " + r.json()["data"]["token"]}


class TestModuleRegistry:
    def test_market_listed_in_module_permissions(self, client: TestClient) -> None:
        auth = _auth(client)
        data = client.get("/api/v1/admin/module-permissions", headers=auth).json()["data"]
        keys = [item["moduleKey"] for item in data["items"]]
        assert "market" in keys, "大盘数据必须出现在模块访问权限里"

    def test_market_listed_in_feature_flags(self, client: TestClient) -> None:
        auth = _auth(client)
        data = client.get("/api/v1/admin/feature-flags", headers=auth).json()["data"]
        flags = data if isinstance(data, list) else data["flags"]
        keys = [item["featureKey"] for item in flags]
        assert "market" in keys, "大盘数据必须有功能开关，否则接口没有 403 兜底"

    def test_effective_exposes_market(self, client: TestClient) -> None:
        data = client.get("/api/v1/access/effective").json()["data"]
        modules = {m["moduleKey"]: m["allowed"] for m in data["modules"]}
        assert modules.get("market") is True
        features = {f["featureKey"]: f["enabled"] for f in data["features"]}
        assert features.get("market") is True


class TestApiGate:
    def test_disabled_feature_blocks_market_api(self, client: TestClient) -> None:
        auth = _auth(client)
        r = client.put("/api/v1/admin/feature-flags/market", headers=auth, json={"enabled": False})
        assert r.status_code == 200, r.text[:200]

        # 依赖在进控制器之前就拒绝，不会真的回源
        blocked = client.get("/api/v1/market/overview")
        assert blocked.status_code == 403, blocked.text[:200]

        client.put("/api/v1/admin/feature-flags/market", headers=auth, json={"enabled": True})

    def test_module_denied_blocks_market_api(self, client: TestClient) -> None:
        auth = _auth(client)
        items = client.get("/api/v1/admin/module-permissions", headers=auth).json()["data"]["items"]
        for item in items:
            if item["moduleKey"] == "market":
                item["allowed"] = False
        saved = client.put("/api/v1/admin/module-permissions", headers=auth, json={
            "role": "USER", "items": items,
        })
        assert saved.status_code == 200, saved.text[:200]

        blocked = client.get("/api/v1/market/overview")
        assert blocked.status_code == 403, blocked.text[:200]

        for item in items:
            if item["moduleKey"] == "market":
                item["allowed"] = True
        client.put("/api/v1/admin/module-permissions", headers=auth, json={
            "role": "USER", "items": items,
        })
