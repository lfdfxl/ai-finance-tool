"""配置导出/导入与备份接口：鉴权、脱敏、落盘、执行与恢复。"""

from __future__ import annotations


from tests.conftest import TEST_ADMIN_PASSWORD
import base64
import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.main as main_module

ADMIN = ("admin", TEST_ADMIN_PASSWORD)


def _login(client: TestClient) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 200, r.text[:300]
    return {"Authorization": "Bearer " + r.json()["data"]["token"]}


def _point_env_to_tmp(client: TestClient, tmp_path: Path) -> None:
    """把 .env 指向临时目录，避免测试污染真实的 backend/.env。"""
    container = client.app.state.container
    container.config_snapshot_service.env_path = tmp_path / ".env"
    container.backup_service.snapshot.env_path = tmp_path / ".env"


class TestAuth:
    @pytest.mark.parametrize("method,path", [
        ("get", "/api/v1/admin/backup/settings"),
        ("get", "/api/v1/admin/backup/records"),
        ("post", "/api/v1/admin/backup/run"),
        ("post", "/api/v1/admin/config/export"),
    ])
    def test_requires_admin(self, client: TestClient, method: str, path: str) -> None:
        assert getattr(client, method)(path).status_code == 401

    def test_public_port_has_no_routes(self, make_settings, monkeypatch) -> None:
        make_settings(ACCESS_MODE="public")
        with TestClient(main_module.create_app()) as c:
            assert c.get("/api/v1/admin/backup/settings").status_code == 404
            assert c.post("/api/v1/admin/config/export", json={}).status_code == 404


class TestSettings:
    def test_defaults(self, client: TestClient) -> None:
        auth = _login(client)
        data = client.get("/api/v1/admin/backup/settings", headers=auth).json()["data"]
        assert data["enabled"] is False
        assert data["targetType"] == "local"
        assert data["frequency"] == "daily"
        assert data["hasPassword"] is False
        assert data["nextRunAt"] is None

    def test_save_hides_password(self, client: TestClient, tmp_path) -> None:
        auth = _login(client)
        payload = {
            "enabled": True, "frequency": "weekly", "timeOfDay": "03:15", "weekday": 5,
            "retention": 4, "targetType": "sftp", "remoteHost": "10.0.0.9",
            "remotePort": 2222, "remoteUser": "backup", "remotePassword": "Sftp@2026",
            "remotePath": "/data/backup", "includeConfig": True, "includeDb": True,
            "dbScope": "config",
        }
        saved = client.put("/api/v1/admin/backup/settings", headers=auth, json=payload)
        assert saved.status_code == 200, saved.text[:300]
        body = saved.json()["data"]
        assert body["hasPassword"] is True
        assert "Sftp@2026" not in saved.text
        assert body["nextRunAt"]

        # 再次保存但不填密码：沿用旧密码，不应被清空
        payload["remotePassword"] = ""
        again = client.put("/api/v1/admin/backup/settings", headers=auth, json=payload)
        assert again.json()["data"]["hasPassword"] is True

    def test_rejects_empty_content_and_missing_host(self, client: TestClient) -> None:
        auth = _login(client)
        base = {"includeConfig": False, "includeDb": False, "targetType": "local"}
        r = client.put("/api/v1/admin/backup/settings", headers=auth, json=base)
        assert r.status_code == 400
        r = client.put("/api/v1/admin/backup/settings", headers=auth, json={
            "targetType": "ftp", "includeConfig": True, "includeDb": True,
        })
        assert r.status_code == 400

    def test_test_target_local(self, client: TestClient, tmp_path) -> None:
        auth = _login(client)
        r = client.post("/api/v1/admin/backup/test", headers=auth, json={
            "targetType": "local", "localDir": str(tmp_path / "bk"),
        })
        data = r.json()["data"]
        assert data["ok"] is True
        assert "可写" in data["message"]


class TestRunAndDownload:
    def test_run_creates_record_and_download(self, client: TestClient, tmp_path) -> None:
        auth = _login(client)
        client.put("/api/v1/admin/backup/settings", headers=auth, json={
            "targetType": "local", "localDir": str(tmp_path / "bk"),
            "includeConfig": True, "includeDb": True, "dbScope": "config", "retention": 3,
        })
        run = client.post("/api/v1/admin/backup/run", headers=auth)
        record = run.json()["data"]
        assert record["status"] == "ok", record
        assert record["sizeBytes"] > 0
        assert record["fileName"].startswith("affin-backup-")
        assert record["fileName"].startswith("affin-backup-")

        records = client.get("/api/v1/admin/backup/records", headers=auth).json()["data"]["records"]
        assert records[0]["id"] == record["id"]
        assert records[0]["trigger"] == "manual"

        download = client.get(f"/api/v1/admin/backup/download/{record['id']}", headers=auth)
        assert download.status_code == 200
        with zipfile.ZipFile(io.BytesIO(download.content)) as zf:
            assert "manifest.json" in zf.namelist()


class TestConfigApi:
    def test_export_preview_import(self, client: TestClient, tmp_path) -> None:
        _point_env_to_tmp(client, tmp_path)
        auth = _login(client)
        exported = client.post("/api/v1/admin/config/export", headers=auth, json={})
        assert exported.status_code == 200, exported.text[:300]
        data = exported.json()["data"]
        assert data["fileName"] == "affin-config.json"
        envelope = data["config"]
        assert envelope["format"] == "affin-config"

        preview = client.post("/api/v1/admin/config/preview", headers=auth,
                              json={"config": envelope})
        assert preview.status_code == 200, preview.text[:300]
        tables = {t["table"]: t for t in preview.json()["data"]["tables"]}
        assert tables["feature_flags"]["existing"] >= 7

        imported = client.post("/api/v1/admin/config/import", headers=auth,
                               json={"config": envelope, "mode": "merge"})
        assert imported.status_code == 200, imported.text[:300]
        result = imported.json()["data"]
        assert result["restartRequired"] is True
        assert (tmp_path / ".env").is_file()

    def test_export_without_body(self, client: TestClient) -> None:
        """前端没传 body 时应按默认参数导出（明文、含密钥）。"""
        auth = _login(client)
        r = client.post("/api/v1/admin/config/export", headers=auth)
        assert r.status_code == 200, r.text[:300]
        assert r.json()["data"]["config"]["encrypted"] is False

    def test_export_without_body(self, client: TestClient) -> None:
        """前端没传 body 时应按默认参数导出（明文、含密钥）。"""
        auth = _login(client)
        r = client.post("/api/v1/admin/config/export", headers=auth)
        assert r.status_code == 200, r.text[:300]
        assert r.json()["data"]["config"]["encrypted"] is False

    def test_encrypted_export(self, client: TestClient) -> None:
        auth = _login(client)
        data = client.post("/api/v1/admin/config/export", headers=auth,
                           json={"passphrase": "s3cret"}).json()["data"]
        assert data["fileName"] == "affin-config-encrypted.json"
        assert data["config"]["encrypted"] is True
        assert "sealed" in data["config"]
        bad = client.post("/api/v1/admin/config/preview", headers=auth,
                          json={"config": data["config"], "passphrase": "wrong"})
        assert bad.status_code == 400

    def test_rejects_foreign_file(self, client: TestClient) -> None:
        auth = _login(client)
        r = client.post("/api/v1/admin/config/preview", headers=auth,
                        json={"config": {"not": "ours"}})
        assert r.status_code == 400


class TestRestoreApi:
    def test_requires_confirm(self, client: TestClient) -> None:
        auth = _login(client)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("manifest.json", '{"format":"affin-backup"}')
        body = {
            "contentBase64": base64.b64encode(buf.getvalue()).decode("ascii"),
            "confirm": "",
        }
        r = client.post("/api/v1/admin/backup/restore", headers=auth, json=body)
        assert r.status_code == 400

    def test_rejects_non_zip(self, client: TestClient) -> None:
        auth = _login(client)
        body = {
            "contentBase64": base64.b64encode(b"not a zip").decode("ascii"),
            "confirm": "RESTORE",
        }
        r = client.post("/api/v1/admin/backup/restore", headers=auth, json=body)
        assert r.status_code == 400

    def test_rejects_bad_base64(self, client: TestClient) -> None:
        auth = _login(client)
        r = client.post("/api/v1/admin/backup/restore", headers=auth,
                        json={"contentBase64": "not-base64!!", "confirm": "RESTORE"})
        assert r.status_code == 400
