"""数据库配置解析：从 .env 读取 DB_* 并拼出连接串。"""

from __future__ import annotations

from pathlib import Path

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
    assert settings.database_url.startswith("postgresql+psycopg://")
