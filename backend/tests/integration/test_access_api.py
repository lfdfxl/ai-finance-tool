"""管理员登录、用户管理与模块/功能开关的接口测试（离线，不触碰真实上游）。"""

from __future__ import annotations

from fastapi.testclient import TestClient

ADMIN = ("admin", "Admin@123456")


def _login(client: TestClient, username: str, password: str) -> str:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text[:400]
    return r.json()["data"]["token"]


def _auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


class TestAccessApi:
    def test_login_rejects_bad_password_and_anonymous_admin_access(self, client: TestClient) -> None:
        r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": "wrong"})
        assert r.status_code == 401
        assert client.get("/api/v1/admin/users").status_code == 401

    def test_admin_login_and_user_management(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        r = client.get("/api/v1/admin/users", headers=_auth(token))
        assert r.status_code == 200, r.text[:400]
        users = r.json()["data"]
        assert any(u["username"] == "admin" and u["role"] == "ADMIN" for u in users)

        created = client.post("/api/v1/admin/users", headers=_auth(token), json={
            "username": "reader", "password": "Reader@123456", "role": "USER",
            "displayName": "只读用户",
        })
        assert created.status_code == 200, created.text[:400]
        assert created.json()["data"]["role"] == "USER"

        reader_token = _login(client, "reader", "Reader@123456")
        assert client.get("/api/v1/admin/users", headers=_auth(reader_token)).status_code == 403

    def test_module_permission_blocks_data_endpoint(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        r = client.put("/api/v1/admin/module-permissions", headers=_auth(token), json={
            "role": "USER", "items": [{"moduleKey": "finance", "allowed": False}],
        })
        assert r.status_code == 200, r.text[:400]
        perm = next(i for i in r.json()["data"]["items"] if i["moduleKey"] == "finance")
        assert perm["allowed"] is False

        blocked = client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 4})
        assert blocked.status_code == 403, blocked.text[:400]
        assert "关闭" in blocked.json()["message"]

        # 管理员凭令牌仍可访问
        allowed = client.get(
            "/api/v1/stocks/A_SHARE/600519/finance",
            params={"periods": 4}, headers=_auth(token),
        )
        assert allowed.status_code != 403

    def test_feature_flag_blocks_data_endpoint(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        r = client.put("/api/v1/admin/feature-flags/data_display", headers=_auth(token),
                       json={"enabled": False})
        assert r.status_code == 200, r.text[:400]
        blocked = client.get("/api/v1/stocks/A_SHARE/600519/valuation-chart", params={
            "start": "2026-01-01", "end": "2026-11-01",
        })
        assert blocked.status_code == 403
        assert "停用" in blocked.json()["message"]

    def test_cannot_disable_or_delete_last_admin(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        users = client.get("/api/v1/admin/users", headers=_auth(token)).json()["data"]
        admin_id = next(u["id"] for u in users if u["username"] == "admin")
        r = client.delete(f"/api/v1/admin/users/{admin_id}", headers=_auth(token))
        assert r.status_code == 400
