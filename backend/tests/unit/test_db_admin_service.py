"""数据库连接管理服务的单元测试：写 .env、密码沿用、回显脱敏。"""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.dto.db_admin import DbConfigRequest
from app.service.db_admin_service import DbAdminService


def _service(tmp_path: Path) -> DbAdminService:
    return DbAdminService(env_path=tmp_path / ".env")


def test_save_keeps_unrelated_keys(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("AUTH_SECRET_KEY=keep-me\nDB_BACKEND=sqlite\n", encoding="utf-8")

    _service(tmp_path).save(DbConfigRequest(
        backend="mysql", host="10.0.0.5", port=0, name="affin", user="root", password="p#1",
    ))

    text = env.read_text(encoding="utf-8")
    assert "AUTH_SECRET_KEY=keep-me" in text
    assert "DB_BACKEND=mysql" in text
    assert "DB_HOST=10.0.0.5" in text
    assert "DB_PORT=3306" in text
    assert 'DB_PASSWORD="p#1"' in text


def test_save_empty_password_keeps_previous(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text(
        'DB_BACKEND=mysql\nDB_HOST=old\nDB_NAME=affin\nDB_USER=root\nDB_PASSWORD="oldpass"\n',
        encoding="utf-8",
    )

    _service(tmp_path).save(DbConfigRequest(
        backend="mysql", host="new-host", name="affin", user="root", password="",
    ))

    text = env.read_text(encoding="utf-8")
    assert "DB_HOST=new-host" in text
    assert 'DB_PASSWORD="oldpass"' in text


def test_duplicate_keys_are_collapsed(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("DB_BACKEND=sqlite\nDB_BACKEND=mysql\n", encoding="utf-8")

    _service(tmp_path).save(DbConfigRequest(
        backend="postgresql", host="pg", name="affin", user="app", password="x",
    ))

    lines = [ln for ln in env.read_text(encoding="utf-8").splitlines() if ln.startswith("DB_BACKEND=")]
    assert lines == ["DB_BACKEND=postgresql"]


def test_describe_never_returns_plain_password(tmp_path: Path) -> None:
    settings = Settings(
        database_url="sqlite:///./data/affin.db",
        db_backend="mysql",
        db_host="db.local",
        db_port=3306,
        db_name="affin",
        db_user="root",
        db_password="super-secret",
    )
    data = _service(tmp_path).describe(settings)
    assert data["backend"] == "mysql"
    assert data["hasPassword"] is True
    assert "super-secret" not in str(data)
    assert "******" in data["databaseUrl"]


def test_describe_reports_pending_restart(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("DB_BACKEND=mysql\nDB_HOST=h\nDB_PORT=3306\nDB_NAME=affin\nDB_USER=root\nDB_PASSWORD=x\n", encoding="utf-8")
    settings = Settings(database_url="sqlite:///./data/affin.db")
    data = _service(tmp_path).describe(settings)
    assert data["restartRequired"] is True
    assert data["pending"]["backend"] == "mysql"


def test_test_sqlite_always_ok(tmp_path: Path) -> None:
    result = _service(tmp_path).test(DbConfigRequest(backend="sqlite", name="./data/x.db"))
    assert result["ok"] is True
    assert "SQLite" in result["message"]


def test_test_remote_missing_fields(tmp_path: Path) -> None:
    result = _service(tmp_path).test(DbConfigRequest(backend="mysql", host="", name="affin", user="root"))
    assert result["ok"] is False
    assert "缺少连接参数" in result["message"]
