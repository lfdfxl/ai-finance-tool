"""数据库配置解析：从 .env 读取 DB_* 并拼出连接串。"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings


def _write(tmp_path: Path, body: str) -> Path:
    env = tmp_path / ".env"
    env.write_text(body, encoding="utf-8")
    return env


def test_mysql_env_composes_url_with_quoted_password(tmp_path: Path) -> None:
    env = _write(
        tmp_path,
        'DB_BACKEND=mysql\nDB_HOST=10.0.0.5\nDB_PORT=3307\nDB_NAME=affin\n'
        'DB_USER=root\nDB_PASSWORD="p#1 x"\n',
    )
    settings = Settings(_env_file=str(env))
    assert settings.db_backend == "mysql"
    assert settings.db_password.get_secret_value() == "p#1 x"
    assert settings.database_url.startswith("mysql+pymysql://root:")
    assert ":3307/affin?charset=utf8mb4" in settings.database_url
    assert "p%231%20x" in settings.database_url
    assert "******" in settings.masked_database_url


def test_sqlite_env_keeps_database_url(tmp_path: Path) -> None:
    env = _write(tmp_path, "DB_BACKEND=sqlite\nDATABASE_URL=sqlite:///./data/custom.db\n")
    settings = Settings(_env_file=str(env))
    assert settings.db_backend == "sqlite"
    assert settings.database_url == "sqlite:///./data/custom.db"
    assert settings.db_kind == "sqlite"


def test_postgres_default_port(tmp_path: Path) -> None:
    env = _write(
        tmp_path,
        "DB_BACKEND=postgresql\nDB_HOST=pg.local\nDB_NAME=affin\nDB_USER=app\nDB_PASSWORD=x\n",
    )
    settings = Settings(_env_file=str(env))
    assert ":5432/affin" in settings.database_url


def test_blank_values_fall_back_to_defaults(tmp_path: Path) -> None:
    """.env 里留空的键按「未配置」处理。

    回归点：DB_PORT= 留空时曾把空串直接送进 int 字段，pydantic 抛
    ValidationError 导致进程起不来 —— 而 .env.example 里 DB_PORT 恰好是空的。
    """
    env = _write(
        tmp_path,
        "DB_BACKEND=sqlite\nDB_HOST=\nDB_PORT=\nDB_NAME=\nDB_USER=\nDB_PASSWORD=\n",
    )
    settings = Settings(_env_file=str(env))
    assert settings.db_port == 0
    assert settings.db_host == ""
    assert settings.database_url.endswith("data/affin.db")


def test_env_example_is_loadable(monkeypatch) -> None:
    """照 README 把 .env.example 复制成 .env 必须能直接启动。"""
    for key in ("DB_BACKEND", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER",
                "DB_PASSWORD", "DATABASE_URL", "AUTH_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    sample = Path(__file__).resolve().parents[2] / ".env.example"
    settings = Settings(_env_file=str(sample))
    assert settings.db_backend == "sqlite"
    assert settings.db_port == 0


# --------------------------------------------------------------------------- 启动守卫
_STRONG = "0123456789abcdef" * 4  # 64 位，仅测试用


def test_default_secret_is_rejected() -> None:
    """仓库已公开，默认密钥等于明文：必须拒绝启动。"""
    settings = Settings(auth_secret_key="dev-only-change-me")
    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        settings.check_auth_secret()


def test_short_secret_is_rejected() -> None:
    settings = Settings(auth_secret_key="short-key")
    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        settings.check_auth_secret()


def test_blank_secret_falls_back_to_default_and_is_rejected(tmp_path: Path) -> None:
    """留空会被 _drop_blank_values 换成公开默认值，同样必须拦住。"""
    env = _write(tmp_path, "AUTH_SECRET_KEY=\n")
    settings = Settings(_env_file=str(env))
    assert settings.auth_secret_key == "dev-only-change-me"
    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        settings.check_auth_secret()


def test_strong_secret_passes() -> None:
    Settings(auth_secret_key=_STRONG).check_auth_secret()


def test_insecure_escape_hatch_allows_weak_secret() -> None:
    """本地开发可显式放行，但必须主动声明。"""
    Settings(
        auth_secret_key="dev-only-change-me", allow_insecure_secret=True
    ).check_auth_secret()


def test_auto_create_admin_with_default_password_is_rejected() -> None:
    settings = Settings(
        auth_secret_key=_STRONG,
        auto_create_admin=True,
        admin_initial_password="Admin@123456",
    )
    with pytest.raises(RuntimeError, match="Admin@123456"):
        settings.check_auth_secret()


def test_auto_create_admin_with_custom_password_passes() -> None:
    Settings(
        auth_secret_key=_STRONG,
        auto_create_admin=True,
        admin_initial_password="Another#Passw0rd",
    ).check_auth_secret()


def test_quote_env_rejects_newline() -> None:
    """值里的换行会把 .env 写成跨行条目，必须直接拒绝。"""
    from app.util.envfile import quote_env

    with pytest.raises(ValueError):
        quote_env("p@ss\nDB_NAME=evil")


def test_write_env_rejects_newline_value(tmp_path: Path) -> None:
    from app.util.envfile import write_env

    with pytest.raises(ValueError):
        write_env(tmp_path / ".env", {"DB_PASSWORD": "a\r\nb"})


def test_quote_env_roundtrip(tmp_path: Path) -> None:
    from app.util.envfile import quote_env, read_env, write_env

    env = tmp_path / ".env"
    raw = 'p#1 "x" \\y'
    write_env(env, {"DB_PASSWORD": quote_env(raw)})
    assert read_env(env)["DB_PASSWORD"] == raw


def test_password_strength_rules() -> None:
    from app.util.security import password_problem

    assert password_problem("87654321") is not None      # 纯数字，且不在常见名单里
    assert password_problem("12345678") is not None      # 常见弱口令
    assert password_problem("abcdefgh") is not None      # 纯字母
    assert password_problem("password") is not None      # 常见弱口令
    assert password_problem("short1") is not None        # 太短
    assert password_problem("SomePass12", "somepass12") is not None  # 与账号相同
    assert password_problem("Admin@123456", "admin") is None
    assert password_problem("Another#Passw0rd") is None
