"""应用配置导出 / 导入：结构、口令封装、.env 落盘与跨库可用性。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import Database
from app.domain.models import AiProviderRow, FeatureFlagRow, UserRow, utcnow
from app.service.config_snapshot import ConfigFormatError, ConfigSnapshotService
from app.util.secretbox import decrypt_secret
from migrations.migrate import run_migrations


def _settings(tmp: Path, name: str = "src") -> Settings:
    return Settings(
        database_url=f"sqlite:///{(tmp / (name + '.db')).as_posix()}",
        auth_secret_key="unit-secret-" + name,
        admin_username="admin",
        admin_initial_password="Admin@123456",
        data_provider_chain="sample",
        db_backend="sqlite",
    )


def _prepare(tmp: Path, name: str = "src") -> tuple[Settings, Database, ConfigSnapshotService]:
    settings = _settings(tmp, name)
    settings.ensure_sqlite_dir()
    run_migrations(settings.database_url)
    db = Database(settings)
    snap = ConfigSnapshotService(settings, env_path=tmp / f"{name}.env")
    with db.transaction() as session:
        session.add(UserRow(
            username="admin", password_hash="$2b$fake", role="ADMIN",
            display_name="管理员", enabled=True, created_at=utcnow(), updated_at=utcnow(),
        ))
        session.add(AiProviderRow(
            vendor="siliconflow", name="硅基流动", base_url="https://api.siliconflow.cn/v1",
            api_key_enc="", api_key_hint="", enabled=True, is_local=False,
            timeout_seconds=60, extra_json="{}", created_at=utcnow(), updated_at=utcnow(),
        ))
    return settings, db, snap


class TestExport:
    def test_contains_config_sections(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
        payload = env["payload"]
        assert env["format"] == "affin-config" and env["version"] == 1
        assert set(payload) == {"appVersion", "database", "settings", "tables"}
        assert payload["database"]["backend"] == "sqlite"
        assert "AUTH_SECRET_KEY" in payload["settings"]
        assert "model_providers" in payload["tables"]
        assert payload["tables"]["users"][0]["username"] == "admin"
        db.dispose()

    def test_provider_key_is_exported_in_plaintext(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            session.query(AiProviderRow).update({"api_key_enc": ""})
            row = session.query(AiProviderRow).one()
            from app.util.secretbox import encrypt_secret

            row.api_key_enc = encrypt_secret("sk-abc12345", settings.auth_secret_key)
        with db.transaction() as session:
            env = snap.export(session)
        provider = env["payload"]["tables"]["model_providers"][0]
        assert provider["apiKey"] == "sk-abc12345"
        db.dispose()

    def test_secrets_can_be_excluded(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session, include_secrets=False)
        assert env["payload"]["settings"]["ADMIN_INITIAL_PASSWORD"] == ""
        assert env["payload"]["database"]["password"] == ""
        db.dispose()


class TestSeal:
    def test_roundtrip_and_wrong_passphrase(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session, passphrase="p@ss-123")
            assert env["encrypted"] is True and "payload" not in env
            payload = snap.parse(env, "p@ss-123")
            assert payload["tables"]["users"][0]["username"] == "admin"
            with pytest.raises(ValueError):
                snap.parse(env, "wrong")
        db.dispose()


class TestPreview:
    def test_counts_and_warnings(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
            view = snap.preview(session, env)
        flags = next(t for t in view["tables"] if t["table"] == "feature_flags")
        assert flags["incoming"] == flags["existing"] >= 7
        assert view["warnings"] == []
        db.dispose()

    def test_rejects_foreign_json(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            with pytest.raises(ConfigFormatError):
                snap.parse({"hello": "world"})
            with pytest.raises(ConfigFormatError):
                snap.parse({"format": "affin-config", "version": 99, "payload": {}})
        db.dispose()


class TestImport:
    def test_merge_into_fresh_database(self, tmp_path) -> None:
        src_settings, src_db, src_snap = _prepare(tmp_path, "src")
        with src_db.transaction() as session:
            env = src_snap.export(session)

        target_settings = _settings(tmp_path, "dst")
        target_settings.ensure_sqlite_dir()
        run_migrations(target_settings.database_url)
        target_db = Database(target_settings)
        target_snap = ConfigSnapshotService(target_settings, env_path=tmp_path / "dst.env")

        with target_db.transaction() as session:
            stats = target_snap.import_config(session, env, mode="replace")

        assert stats["tables"]["users"]["inserted"] == 1
        assert stats["tables"]["model_providers"]["inserted"] == 1
        assert stats["tables"]["feature_flags"]["updated"] >= 7

        # .env 落盘：数据库参数 + 运行参数都在，且值被引号包裹
        text = (tmp_path / "dst.env").read_text(encoding="utf-8")
        assert 'DB_BACKEND="sqlite"' in text
        assert 'DATA_PROVIDER_CHAIN="sample"' in text
        assert "AUTH_SECRET_KEY" in text

        # 厂商密钥用目标机的 AUTH_SECRET_KEY 重新加密，可被目标机解开
        with target_db.transaction() as session:
            provider = session.query(AiProviderRow).one()
            key = decrypt_secret(provider.api_key_enc, target_settings.auth_secret_key)
        assert key is not None

        src_db.dispose()
        target_db.dispose()

    def test_merge_does_not_touch_existing(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
            env["payload"]["tables"]["feature_flags"][0]["enabled"] = False
            first_key = env["payload"]["tables"]["feature_flags"][0]["feature_key"]
            stats = snap.import_config(session, env, mode="merge")
        assert stats["tables"]["feature_flags"]["inserted"] == 0
        with db.transaction() as session:
            row = session.query(FeatureFlagRow).filter_by(feature_key=first_key).one()
            assert row.enabled is True  # 原值未被覆盖
        db.dispose()

    def test_import_without_database_section_keeps_db_env(self, tmp_path) -> None:
        """配置包没有 database 段时不得改写 DB_*，否则会把本机切回 SQLite。"""
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
            env["payload"].pop("database")
            snap.import_config(session, env, mode="merge")
        text = (tmp_path / "src.env").read_text(encoding="utf-8")
        assert "DB_BACKEND" not in text
        assert "DB_HOST" not in text
        db.dispose()

    def test_import_without_database_section_keeps_db_env(self, tmp_path) -> None:
        """配置包没有 database 段时不得改写 DB_*，否则会把本机切回 SQLite。"""
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
            env["payload"].pop("database")
            snap.import_config(session, env, mode="merge")
        text = (tmp_path / "src.env").read_text(encoding="utf-8")
        assert "DB_BACKEND" not in text
        assert "DB_HOST" not in text
        db.dispose()

    def test_replace_updates_existing(self, tmp_path) -> None:
        settings, db, snap = _prepare(tmp_path)
        with db.transaction() as session:
            env = snap.export(session)
            item = env["payload"]["tables"]["feature_flags"][0]
            item["enabled"] = False
            key = item["feature_key"]
            snap.import_config(session, env, mode="replace")
        with db.transaction() as session:
            assert session.query(FeatureFlagRow).filter_by(feature_key=key).one().enabled is False
        db.dispose()
