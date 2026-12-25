"""备份服务：包结构、执行记录、保留份数、调度时间、恢复。"""

from __future__ import annotations

import json
import os
import zipfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.db.session import Database
from app.domain.models import (
    AiProviderRow,
    DailyMetric,
    FeatureFlagRow,
    SectorBoardRow,
    Stock,
    StockValuationDailyRow,
    utcnow,
)
from app.dto.backup import BackupSettingsRequest
from app.service.backup_service import BackupService, next_run_at
from app.service.config_snapshot import ConfigSnapshotService
from migrations.migrate import run_migrations


def _service(tmp_path: Path) -> tuple[Settings, Database, BackupService]:
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'backup.db').as_posix()}",
        auth_secret_key="backup-secret",
        admin_username="admin",
        admin_initial_password="Admin@123456",
        db_backend="sqlite",
        data_provider_chain="sample",
    )
    settings.ensure_sqlite_dir()
    run_migrations(settings.database_url)
    db = Database(settings)
    snap = ConfigSnapshotService(settings, env_path=tmp_path / ".env")
    return settings, db, BackupService(settings, db, snap)


def _local_request(tmp_path: Path, **overrides) -> BackupSettingsRequest:
    data = dict(
        enabled=False,
        frequency="daily",
        timeOfDay="02:30",
        retention=3,
        targetType="local",
        localDir=str(tmp_path / "backups"),
        includeConfig=True,
        includeDb=True,
        dbScope="config",
    )
    data.update(overrides)
    return BackupSettingsRequest(**data)


class TestPackage:
    def test_contains_manifest_config_and_tables(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path))
        record = svc.run("manual")
        assert record["status"] == "ok", record
        path = Path(record["location"])
        assert path.is_file()
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            manifest = json.loads(zf.read("manifest.json"))
            config = json.loads(zf.read("config.json"))
        assert "manifest.json" in names and "config.json" in names
        assert "data/feature_flags.json" in names
        assert manifest["format"] == "affin-backup"
        assert manifest["counts"]["feature_flags"] >= 7
        assert config["format"] == "affin-config"
        db.dispose()

    def test_config_only_has_no_data_directory(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, includeDb=False))
        record = svc.run()
        with zipfile.ZipFile(record["location"]) as zf:
            assert not [n for n in zf.namelist() if n.startswith("data/")]
            assert json.loads(zf.read("manifest.json"))["includeDb"] is False
        db.dispose()

    def test_second_run_is_rejected_while_busy(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path))
        assert svc._run_lock.acquire(blocking=False)
        try:
            with pytest.raises(ValueError):
                svc.run()
        finally:
            svc._run_lock.release()
        db.dispose()

    def test_requires_at_least_one_content(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        with pytest.raises(ValueError):
            svc.save(_local_request(tmp_path, includeConfig=False, includeDb=False))
        db.dispose()

    def test_remote_package_omits_secrets(self, tmp_path) -> None:
        """远端目标（ftp/tftp 有明文协议）打出的包不能带密钥。"""
        settings, db, svc = _service(tmp_path)
        folder = tmp_path / "remote"
        folder.mkdir()
        package = svc._build_package(folder, include_secrets=False)
        with zipfile.ZipFile(package) as zf:
            manifest = json.loads(zf.read("manifest.json"))
        assert "不含密钥" in manifest["note"]
        if os.name == "posix":
            # Windows 上 chmod 只影响只读位，权限断言只在 POSIX 有效
            assert package.stat().st_mode & 0o777 == 0o600
        db.dispose()

    def test_download_path_rejects_arbitrary_file(self, tmp_path) -> None:
        """location 被写脏时不能变成任意文件下载器。"""
        from app.domain.models import BackupRecordRow

        settings, db, svc = _service(tmp_path)
        secret = tmp_path / "passwd"
        secret.write_text("secret", encoding="utf-8")
        with db.transaction() as session:
            row = BackupRecordRow(
                trigger_type="manual", status="ok", target_type="local",
                location=str(secret), file_name="passwd", size_bytes=6, message="",
            )
            session.add(row)
            session.flush()
            record_id = row.id
        with pytest.raises(ValueError):
            svc.download_path(record_id)
        db.dispose()


class TestRun:
    def test_records_are_newest_first_and_finish_state(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path))
        first = svc.run()
        second = svc.run("auto")
        records = svc.records()
        assert records[0]["id"] == second["id"]
        assert records[1]["id"] == first["id"]
        assert records[0]["trigger"] == "auto"
        assert records[0]["fileName"].startswith("affin-backup-")
        assert records[0]["fileName"].startswith("affin-backup-")
        assert all(r["status"] == "ok" and r["sizeBytes"] > 0 for r in records)
        stamp = svc.view()["lastRunAt"]
        assert stamp and svc.view()["lastStatus"] == "ok"
        db.dispose()

    def test_retention_prunes_old_packages(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, retention=2))
        for _ in range(4):
            svc.run()
        files = list((tmp_path / "backups").glob("affin-backup-*.zip"))
        assert len(files) == 2
        db.dispose()

    def test_same_second_backups_do_not_overwrite(self, tmp_path) -> None:
        """一秒内连续备份必须产生不同文件（曾因文件名只精确到秒而互相覆盖）。"""
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, retention=10))
        names = {Path(svc.run()["location"]).name for _ in range(3)}
        assert len(names) == 3
        assert len(list((tmp_path / "backups").glob("affin-backup-*.zip"))) == 3
        db.dispose()

    def test_failure_is_recorded(self, tmp_path, monkeypatch) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, targetType="ftp", remoteHost="127.0.0.1", remotePort=1))

        from app.service import backup_service as module
        from app.util.transfer import TransferError

        def _boom(*_a, **_k):
            raise TransferError("connect refused")

        monkeypatch.setattr(module, "upload", _boom)
        record = svc.run()
        assert record["status"] == "failed"
        assert "connect refused" in record["message"]
        assert svc.view()["lastStatus"] == "failed"
        db.dispose()


class TestTime:
    def test_local_iso_preserves_instant(self) -> None:
        """naive 时间按 UTC 解释，转本地时区后仍是同一时刻（换机器也成立）。"""
        from datetime import datetime, timezone

        from app.service.backup_service import local_iso

        utc = datetime(2026, 11, 26, 13, 47, 49, tzinfo=timezone.utc)
        assert datetime.fromisoformat(local_iso(utc)) == utc
        naive = datetime(2026, 11, 26, 13, 47, 49)
        assert datetime.fromisoformat(local_iso(naive)) == utc
        assert local_iso(None) is None


class TestSchedule:
    @staticmethod
    def _row(**kwargs):
        from app.domain.models import BackupSettingRow

        base = dict(id=1, enabled=True, frequency="daily", time_of_day="02:30",
                    weekday=1, day_of_month=1, retention=7, target_type="local",
                    local_dir="./backups", remote_host="", remote_port=0, remote_user="",
                    remote_password_enc="", remote_path="", remote_secure=False,
                    include_config=True, include_db=True, db_scope="config",
                    updated_at=utcnow(), last_status="", last_message="")
        base.update(kwargs)
        return BackupSettingRow(**base)

    def test_daily(self) -> None:
        row = self._row()
        assert next_run_at(row, datetime(2026, 11, 26, 21, 0)) == datetime(2026, 11, 27, 2, 30)
        assert next_run_at(row, datetime(2026, 11, 26, 1, 0)) == datetime(2026, 11, 26, 2, 30)

    def test_weekly(self) -> None:
        row = self._row(frequency="weekly", weekday=1)  # 周一
        assert next_run_at(row, datetime(2026, 11, 26, 21, 0)) == datetime(2026, 11, 30, 2, 30)

    def test_monthly(self) -> None:
        row = self._row(frequency="monthly", day_of_month=5)
        assert next_run_at(row, datetime(2026, 11, 26, 21, 0)) == datetime(2026, 12, 5, 2, 30)
        assert next_run_at(row, datetime(2026, 12, 6, 0, 0)) == datetime(2027, 1, 5, 2, 30)

    def test_disabled_has_no_next_run(self) -> None:
        assert next_run_at(self._row(enabled=False)) is None

    def test_due_waits_for_first_schedule(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path))  # enabled=False
        assert svc.due() is False
        svc.save(_local_request(tmp_path, enabled=True, timeOfDay="00:00"))
        # 刚保存时参考点是 updated_at（现在），下一次触发在明天 00:00
        assert svc.due() is False
        db.dispose()


    def test_due_is_false_right_after_run(self, tmp_path) -> None:
        """跑过一次后不能再次判定到期。

        回归点：last_run_at 存的是 UTC，而 now 是本地时间；直接比较会差 8 小时，
        让「今天 15:00 已执行」被判成「还没到 15:00」，从而每 30 秒重复备份。
        """
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, enabled=True, timeOfDay="15:00"))
        svc.run()
        assert svc.due() is False
        db.dispose()


    def test_due_is_false_right_after_run(self, tmp_path) -> None:
        """跑过一次后不能再次判定到期。

        回归点：last_run_at 存的是 UTC，而 now 是本地时间；直接比较会差 8 小时，
        让「今天 15:00 已执行」被判成「还没到 15:00」，从而每 30 秒重复备份。
        """
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path, enabled=True, timeOfDay="15:00"))
        svc.run()
        assert svc.due() is False
        db.dispose()


class TestRestore:
    def test_read_entry_limits_actual_bytes(self, tmp_path) -> None:
        """限额按真正解压出的字节算，不信 zip 头声明的 file_size。"""
        package = tmp_path / "bomb.zip"
        with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("data/huge.json", "0" * (2 * 1024 * 1024))
        with zipfile.ZipFile(package) as zf:
            with pytest.raises(ValueError):
                # 条目实际解压 2MB，超过 1MB 限额即中止（不看头部声明值）
                BackupService._read_entry(zf, "data/huge.json", 1024 * 1024)

    def test_restore_replaces_flags_and_requires_confirm(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        svc.save(_local_request(tmp_path))
        record = svc.run()
        with db.transaction() as session:
            session.query(FeatureFlagRow).filter_by(feature_key="ai_app").update({"enabled": False})

        with pytest.raises(ValueError):
            svc.restore(Path(record["location"]).read_bytes(), "config", "")

        result = svc.restore(Path(record["location"]).read_bytes(), "config", "RESTORE")
        assert result["restartRequired"] is True
        with db.transaction() as session:
            assert session.query(FeatureFlagRow).filter_by(feature_key="ai_app").one().enabled is True
        db.dispose()

    def test_restore_all_keeps_reencrypted_api_keys(self, tmp_path) -> None:
        """跨机器恢复：data/ 里的旧密文不能覆盖 config.json 重新加密后的密钥。"""
        from app.util.secretbox import decrypt_secret, encrypt_secret

        src_settings, src_db, src_svc = _service(tmp_path)
        with src_db.transaction() as session:
            session.add(AiProviderRow(
                vendor="siliconflow", name="硅基流动", base_url="https://api.siliconflow.cn/v1",
                api_key_enc=encrypt_secret("sk-cross-machine", src_settings.auth_secret_key),
                api_key_hint="••••hine", enabled=True, is_local=False,
                timeout_seconds=60, extra_json="{}", created_at=utcnow(), updated_at=utcnow(),
            ))
        src_svc.save(_local_request(tmp_path, dbScope="all"))
        record = src_svc.run()

        target_settings = Settings(
            database_url=f"sqlite:///{(tmp_path / 'target.db').as_posix()}",
            auth_secret_key="another-machine-key",
            db_backend="sqlite",
            admin_username="admin",
            admin_initial_password="Admin@123456",
        )
        target_settings.ensure_sqlite_dir()
        run_migrations(target_settings.database_url)
        target_db = Database(target_settings)
        target_svc = BackupService(
            target_settings, target_db,
            ConfigSnapshotService(target_settings, env_path=tmp_path / "target.env"),
        )
        target_svc.restore(Path(record["location"]).read_bytes(), "all", "RESTORE")

        # 导入会把备份里的 AUTH_SECRET_KEY 写进 .env，重启后生效的就是源机密钥，
        # 因此密文必须能用源机密钥解开（否则重启后厂商密钥全废）。
        assert src_settings.auth_secret_key in (tmp_path / "target.env").read_text(encoding="utf-8")
        with target_db.transaction() as session:
            row = session.query(AiProviderRow).one()
            assert decrypt_secret(row.api_key_enc, src_settings.auth_secret_key) == "sk-cross-machine"
        src_db.dispose()
        target_db.dispose()

    def test_restore_all_keeps_reencrypted_api_keys(self, tmp_path) -> None:
        """跨机器恢复：data/ 里的旧密文不能覆盖 config.json 重新加密后的密钥。"""
        from app.util.secretbox import decrypt_secret, encrypt_secret

        src_settings, src_db, src_svc = _service(tmp_path)
        with src_db.transaction() as session:
            session.add(AiProviderRow(
                vendor="siliconflow", name="硅基流动", base_url="https://api.siliconflow.cn/v1",
                api_key_enc=encrypt_secret("sk-cross-machine", src_settings.auth_secret_key),
                api_key_hint="••••hine", enabled=True, is_local=False,
                timeout_seconds=60, extra_json="{}", created_at=utcnow(), updated_at=utcnow(),
            ))
        src_svc.save(_local_request(tmp_path, dbScope="all"))
        record = src_svc.run()

        target_settings = Settings(
            database_url=f"sqlite:///{(tmp_path / 'target.db').as_posix()}",
            auth_secret_key="another-machine-key",
            db_backend="sqlite",
            admin_username="admin",
            admin_initial_password="Admin@123456",
        )
        target_settings.ensure_sqlite_dir()
        run_migrations(target_settings.database_url)
        target_db = Database(target_settings)
        target_svc = BackupService(
            target_settings, target_db,
            ConfigSnapshotService(target_settings, env_path=tmp_path / "target.env"),
        )
        target_svc.restore(Path(record["location"]).read_bytes(), "all", "RESTORE")

        # 导入会把备份里的 AUTH_SECRET_KEY 写进 .env，重启后生效的就是源机密钥，
        # 因此密文必须能用源机密钥解开（否则重启后厂商密钥全废）。
        assert src_settings.auth_secret_key in (tmp_path / "target.env").read_text(encoding="utf-8")
        with target_db.transaction() as session:
            row = session.query(AiProviderRow).one()
            assert decrypt_secret(row.api_key_enc, src_settings.auth_secret_key) == "sk-cross-machine"
        src_db.dispose()
        target_db.dispose()

    def test_empty_users_table_does_not_wipe_accounts(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        from app.domain.models import UserRow

        with db.transaction() as session:
            session.add(UserRow(
                username="admin", password_hash="x", role="ADMIN", display_name="管理员",
                enabled=True, created_at=utcnow(), updated_at=utcnow(),
            ))
        buf = tmp_path / "empty-users.zip"
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("manifest.json", '{"format":"affin-backup","version":1}')
            zf.writestr("data/users.json", "[]")
        result = svc.restore(buf.read_bytes(), "all", "RESTORE")
        assert result["tables"]["users"]["skipped"] == "empty"
        with db.transaction() as session:
            assert session.query(UserRow).count() == 1
        db.dispose()

    def test_empty_users_table_does_not_wipe_accounts(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        from app.domain.models import UserRow

        with db.transaction() as session:
            session.add(UserRow(
                username="admin", password_hash="x", role="ADMIN", display_name="管理员",
                enabled=True, created_at=utcnow(), updated_at=utcnow(),
            ))
        buf = tmp_path / "empty-users.zip"
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("manifest.json", '{"format":"affin-backup","version":1}')
            zf.writestr("data/users.json", "[]")
        result = svc.restore(buf.read_bytes(), "all", "RESTORE")
        assert result["tables"]["users"]["skipped"] == "empty"
        with db.transaction() as session:
            assert session.query(UserRow).count() == 1
        db.dispose()

    def test_rejects_non_backup_zip(self, tmp_path) -> None:
        settings, db, svc = _service(tmp_path)
        bad = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("hello.txt", "x")
        with pytest.raises(ValueError):
            svc.restore(bad.read_bytes(), "config", "RESTORE")
        db.dispose()

    def test_backup_all_excludes_derived_sector_tables(self, tmp_path) -> None:
        """sector_board 与底座同为派生表：不进备份，恢复时也不动本地数据。"""
        settings, db, svc = _service(tmp_path)
        with db.transaction() as session:
            board = SectorBoardRow(name="银行")
            session.add(board)
            session.flush()
            board_id = board.id
            session.add(StockValuationDailyRow(
                code="600000",
                trade_date="2026-12-25",
                board_id=board_id,
                pe_ttm=Decimal("10.123456"),
                pb_mrq=Decimal("0.503800"),
                total_mv=Decimal("4133238759558.61"),
            ))
        svc.save(_local_request(tmp_path, dbScope="all"))
        record = svc.run()
        assert record["status"] == "ok", record
        with zipfile.ZipFile(record["location"]) as zf:
            names = set(zf.namelist())
        assert "data/sector_board.json" not in names
        assert "data/stock_valuation_daily.json" not in names

        result = svc.restore(Path(record["location"]).read_bytes(), "all", "RESTORE")
        assert result["tables"]["stocks"]["restored"] == 0
        with db.transaction() as session:
            assert session.query(SectorBoardRow).count() == 1
            row = session.query(StockValuationDailyRow).one()
            assert row.board_id == board_id
            assert row.total_mv == Decimal("4133238759558.61")
        db.dispose()

    def test_restore_all_orders_parent_tables_before_children(self, tmp_path) -> None:
        """跨机器空库恢复：父表 stocks 必须先于子表 daily_metrics 写入。"""
        src_dir = tmp_path / "src"
        dst_dir = tmp_path / "dst"
        src_dir.mkdir()
        dst_dir.mkdir()
        src_settings, src_db, src_svc = _service(src_dir)
        with src_db.transaction() as session:
            stock = Stock(market="A_SHARE", code="600000", name="浦发银行", currency="CNY")
            session.add(stock)
            session.flush()
            session.add(DailyMetric(
                stock_id=stock.id,
                trade_date=datetime(2026, 12, 25),
                close_price=Decimal("10.5000"),
                source="eastmoney",
                is_sample=False,
            ))
        src_svc.save(_local_request(src_dir, dbScope="all"))
        record = src_svc.run()
        assert record["status"] == "ok", record

        dst_settings, dst_db, dst_svc = _service(dst_dir)
        result = dst_svc.restore(Path(record["location"]).read_bytes(), "all", "RESTORE")
        assert result["tables"]["stocks"]["restored"] == 1
        assert result["tables"]["daily_metrics"]["restored"] == 1
        with dst_db.transaction() as session:
            assert session.query(Stock).count() == 1
            metric = session.query(DailyMetric).one()
            assert metric.stock_id == 1
            assert metric.close_price == Decimal("10.5000")
        src_db.dispose()
        dst_db.dispose()
