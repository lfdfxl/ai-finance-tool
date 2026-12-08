"""双端口隔离：public(8848) 只读，admin(8849) 才提供管理接口。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import Settings


def _client(make_settings, monkeypatch, mode: str) -> TestClient:
    make_settings(ACCESS_MODE=mode)
    return TestClient(main_module.create_app())


class TestPortIsolation:
    def test_public_mode_has_no_admin_routes(self, make_settings, monkeypatch) -> None:
        """普通端口上管理接口与登录接口都不挂载（404），带令牌也访问不到。"""
        with _client(make_settings, monkeypatch, "public") as c:
            assert c.get("/api/v1/admin/users").status_code == 404
            assert c.post("/api/v1/auth/login", json={
                "username": "admin", "password": TEST_ADMIN_PASSWORD
            }).status_code == 404
            assert c.get("/api/v1/admin/service/control").status_code == 404

    def test_public_mode_serves_index_html(self, make_settings, monkeypatch) -> None:
        """普通端口首页是数据展示页，不含管理员 DOM。"""
        with _client(make_settings, monkeypatch, "public") as c:
            r = c.get("/")
            assert r.status_code == 200
            assert "股票估值" in r.text or "AI金融数据工具" in r.text
            assert "adminLoginBtn" not in r.text
            assert "admin-panel" not in r.text

    def test_public_mode_effective_ignores_token(self, make_settings, monkeypatch) -> None:
        """普通端口即使带管理员令牌，生效配置也必须按 USER 视角返回。"""
        # 先在 admin 模式造一个管理员令牌
        with _client(make_settings, monkeypatch, "admin") as admin_c:
            login = admin_c.post("/api/v1/auth/login", json={
                "username": "admin", "password": TEST_ADMIN_PASSWORD
            })
            assert login.status_code == 200
            token = login.json()["data"]["token"]

        with _client(make_settings, monkeypatch, "public") as c:
            r = c.get("/api/v1/access/effective", headers={"Authorization": "Bearer " + token})
            assert r.status_code == 200
            data = r.json()["data"]
            assert data["authenticated"] is False
            assert data["role"] == "USER"
            assert data["user"] is None

    def test_admin_mode_serves_admin_html_and_routes(self, make_settings, monkeypatch) -> None:
        """管理端口首页是 admin.html，管理接口挂载，服务控制需登录。"""
        with _client(make_settings, monkeypatch, "admin") as c:
            r = c.get("/")
            assert r.status_code == 200
            assert "管理后台" in r.text
            assert "loginForm" in r.text
            # 服务控制未登录返回 401
            assert c.post("/api/v1/admin/service/control", json={"action": "restart"}).status_code == 401

    def test_access_mode_validation(self) -> None:
        with pytest.raises(ValueError):
            Settings(ACCESS_MODE="root")
