"""数据库连接管理接口测试（管理端口鉴权、脱敏、.env 落盘、public 404）。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
from fastapi.testclient import TestClient

import app.main as main_module

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


def _login(client: TestClient) -> str:
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text[:300]
    return r.json()["data"]["token"]


def _auth(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


class TestDbAdminApi:
    def test_requires_admin(self, client: TestClient) -> None:
        assert client.get("/api/v1/admin/db-config").status_code == 401
        assert client.post("/api/v1/admin/db-test", json={"backend": "sqlite"}).status_code == 401

    def test_describe_sqlite(self, client: TestClient) -> None:
        token = _login(client)
        r = client.get("/api/v1/admin/db-config", headers=_auth(token))
        assert r.status_code == 200, r.text[:300]
        data = r.json()["data"]
        assert data["backend"] == "sqlite"
        assert data["databaseUrl"].startswith("sqlite")
        assert data["hasPassword"] is False
        assert data["supported"] == ["sqlite", "mysql", "postgresql"]

    def test_test_sqlite_connection(self, client: TestClient) -> None:
        token = _login(client)
        r = client.post(
            "/api/v1/admin/db-test",
            headers=_auth(token),
            json={"backend": "sqlite", "name": "./data/probe.db"},
        )
        assert r.status_code == 200
        assert r.json()["data"]["ok"] is True

    def test_save_writes_env_and_never_echoes_password(
        self, client: TestClient, tmp_path, monkeypatch
    ) -> None:
        env = tmp_path / ".env"
        container = client.app.state.container
        monkeypatch.setattr(container.db_admin_service, "env_path", env)
        token = _login(client)

        r = client.put(
            "/api/v1/admin/db-config",
            headers=_auth(token),
            json={
                "backend": "mysql",
                "host": "10.0.0.9",
                "port": 3306,
                "name": "affin",
                "user": "root",
                "password": "S3cret#x",
            },
        )
        assert r.status_code == 200, r.text[:300]
        data = r.json()["data"]
        assert data["restartRequired"] is True
        assert "S3cret#x" not in r.text, "响应不能回显明文密码"

        text = env.read_text(encoding="utf-8")
        assert "DB_BACKEND=mysql" in text
        assert "DB_HOST=10.0.0.9" in text
        assert "DB_PASSWORD=" in text

    def test_save_missing_fields_rejected(self, client: TestClient, tmp_path, monkeypatch) -> None:
        container = client.app.state.container
        monkeypatch.setattr(container.db_admin_service, "env_path", tmp_path / ".env")
        token = _login(client)
        r = client.put(
            "/api/v1/admin/db-config",
            headers=_auth(token),
            json={"backend": "postgresql", "host": "", "name": "affin", "user": "app"},
        )
        assert r.status_code == 400, r.text[:300]

    def test_public_mode_has_no_db_routes(self, make_settings, monkeypatch) -> None:
        make_settings(ACCESS_MODE="public")
        with TestClient(main_module.create_app()) as c:
            assert c.get("/api/v1/admin/db-config").status_code == 404
            assert c.post("/api/v1/admin/db-test", json={"backend": "sqlite"}).status_code == 404
