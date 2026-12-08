"""首次运行初始化接口：空库可建号、建完即锁定、public 端口不存在。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import get_settings


def _client(make_settings, monkeypatch, auto_create: bool = False) -> TestClient:
    make_settings(ACCESS_MODE="admin", AUTO_CREATE_ADMIN="true" if auto_create else "false")
    return TestClient(main_module.create_app())


class TestStatus:
    def test_fresh_database_is_not_initialized(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch) as c:
            data = c.get("/api/v1/setup/status").json()["data"]
            assert data["initialized"] is False
            assert data["userCount"] == 0
            assert data["defaultUsername"] == "admin"

    def test_after_init_status_is_true(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch) as c:
            c.post("/api/v1/setup/admin", json={
                "username": "admin", "password": "Str0ng-Pass", "confirmPassword": "Str0ng-Pass",
            })
            data = c.get("/api/v1/setup/status").json()["data"]
            assert data["initialized"] is True
            assert data["userCount"] == 1


class TestInitialize:
    def test_creates_admin_and_returns_usable_token(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch) as c:
            r = c.post("/api/v1/setup/admin", json={
                "username": "root.admin", "password": "Str0ng-Pass",
                "confirmPassword": "Str0ng-Pass", "displayName": "运维",
            })
            assert r.status_code == 200, r.text[:300]
            data = r.json()["data"]
            assert data["user"]["role"] == "ADMIN"
            assert data["token"]

            # 返回的令牌可直接访问管理接口
            me = c.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + data["token"]})
            assert me.status_code == 200
            assert me.json()["data"]["username"] == "root.admin"

            # 新密码也能正常登录
            login = c.post("/api/v1/auth/login", json={
                "username": "root.admin", "password": "Str0ng-Pass",
            })
            assert login.status_code == 200

    def test_second_call_is_forbidden(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch) as c:
            first = c.post("/api/v1/setup/admin", json={
                "username": "admin", "password": "Str0ng-Pass", "confirmPassword": "Str0ng-Pass",
            })
            assert first.status_code == 200
            second = c.post("/api/v1/setup/admin", json={
                "username": "admin2", "password": "Str0ng-Pass", "confirmPassword": "Str0ng-Pass",
            })
            assert second.status_code == 403

    @pytest.mark.parametrize("payload,fragment", [
        ({"username": "ab", "password": "Str0ng-Pass", "confirmPassword": "Str0ng-Pass"}, "账号"),
        ({"username": "admin", "password": "short1", "confirmPassword": "short1"}, "至少 8 位"),
        ({"username": "admin", "password": "admin", "confirmPassword": "admin"}, "至少 8 位"),
        ({"username": "admin", "password": "password", "confirmPassword": "password"}, "过于常见"),
        ({"username": "admin", "password": "abcdefgh", "confirmPassword": "abcdefgh"}, "两类"),
        ({"username": "admin", "password": "Str0ng-Pass", "confirmPassword": "Other-Pass1"}, "不一致"),
    ])
    def test_rejects_bad_input(self, make_settings, monkeypatch, payload, fragment) -> None:
        with _client(make_settings, monkeypatch) as c:
            r = c.post("/api/v1/setup/admin", json=payload)
            assert r.status_code == 400, r.text[:200]
            assert fragment in r.json()["message"]

    def test_password_is_hashed(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch) as c:
            c.post("/api/v1/setup/admin", json={
                "username": "admin", "password": "Str0ng-Pass", "confirmPassword": "Str0ng-Pass",
            })
            from sqlalchemy import select

            from app.domain.models import UserRow

            container = c.app.state.container
            with container.db.session() as session:
                row = session.execute(select(UserRow)).scalar_one()
                assert row.password_hash != "Str0ng-Pass"
                assert row.password_hash.startswith("pbkdf2_sha256$")


class TestAutoCreateFlag:
    def test_auto_create_still_works(self, make_settings, monkeypatch) -> None:
        with _client(make_settings, monkeypatch, auto_create=True) as c:
            data = c.get("/api/v1/setup/status").json()["data"]
            assert data["initialized"] is True
            login = c.post("/api/v1/auth/login", json={
                "username": "admin", "password": TEST_ADMIN_PASSWORD,
            })
            assert login.status_code == 200

    def test_public_port_hides_setup(self, make_settings, monkeypatch) -> None:
        make_settings(ACCESS_MODE="public", AUTO_CREATE_ADMIN="false")
        with TestClient(main_module.create_app()) as c:
            assert c.get("/api/v1/setup/status").status_code == 404
            assert c.post("/api/v1/setup/admin", json={
                "username": "admin", "password": "Str0ng-Pass",
            }).status_code == 404
