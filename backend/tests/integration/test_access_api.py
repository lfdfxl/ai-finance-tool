"""管理员登录、用户管理与模块/功能开关的接口测试（离线，不触碰真实上游）。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
from fastapi.testclient import TestClient

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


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

    def test_old_token_dies_after_password_change(self, client: TestClient) -> None:
        """改密后旧令牌立即失效：令牌里带的是口令指纹，不是「签出去就一直有效」。"""
        token = _login(client, *ADMIN)
        created = client.post("/api/v1/admin/users", headers=_auth(token), json={
            "username": "reader2", "password": "Reader@123456", "role": "USER",
            "displayName": "只读用户2",
        })
        assert created.status_code == 200, created.text[:400]
        user_id = created.json()["data"]["id"]
        old = _login(client, "reader2", "Reader@123456")
        assert client.get("/api/v1/auth/me", headers=_auth(old)).status_code == 200

        r = client.patch(f"/api/v1/admin/users/{user_id}", headers=_auth(token),
                         json={"password": "Another#2026"})
        assert r.status_code == 200, r.text[:400]

        assert client.get("/api/v1/auth/me", headers=_auth(old)).status_code == 401
        assert _login(client, "reader2", "Another#2026")

    def test_weak_password_rejected_on_create(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        r = client.post("/api/v1/admin/users", headers=_auth(token), json={
            "username": "weakuser", "password": "abcdefgh", "role": "USER",
            "displayName": "弱口令",
        })
        assert r.status_code == 400
        assert "至少两类" in r.text

    def test_module_permission_blocks_data_endpoint(self, client: TestClient) -> None:
        token = _login(client, *ADMIN)
        r = client.put("/api/v1/admin/module-permissions", headers=_auth(token), json={
            "role": "USER", "items": [{"moduleKey": "finance", "allowed": False}],
        })
        assert r.status_code == 200, r.text[:400]
        perm = next(i for i in r.json()["data"]["items"] if i["moduleKey"] == "finance")
        assert perm["allowed"] is False
        assert perm["name"] == "财报数据", "模块项应带中文展示名供前端统一显示中文"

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

    def test_service_control_whitelist_and_detached_launch(self, client, monkeypatch) -> None:
        """服务控制只接受白名单动作，且经 WMI 创建脱离作业对象的独立进程。"""
        import app.controller.service_control as sc

        captured = {}

        def fake_popen(args, **kwargs):
            captured["args"] = args
            return object()

        monkeypatch.setattr(sc.subprocess, "Popen", fake_popen)
        token = _login(client, *ADMIN)

        # 非法动作被 DTO 拒绝（杜绝任意命令注入）
        bad = client.post("/api/v1/admin/service/control", headers=_auth(token),
                          json={"action": "shutdown -s"})
        assert bad.status_code == 400

        ok = client.post("/api/v1/admin/service/control", headers=_auth(token),
                         json={"action": "restart"})
        assert ok.status_code == 200, ok.text[:400]
        # 命令走 WMI(Win32_Process.Create) 与 restart-task.ps1，且带白名单 action
        args = " ".join(str(a) for a in captured.get("args", []))
        assert "Invoke-CimMethod" in args
        assert "Win32_Process" in args
        assert "restart-task.ps1" in args
        assert "-Action restart" in args
        # 响应明确提示会重启，需稍候刷新
        assert "重启" in ok.json()["data"]["message"]
