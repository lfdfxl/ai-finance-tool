"""数据库连接串构造与脱敏的单元测试。"""

from __future__ import annotations

import pytest

from app.util.db_url import (
    DEFAULT_PORTS,
    build_database_url,
    detect_kind,
    mask_url,
    missing_fields,
)


def test_sqlite_default_and_custom_path():
    assert build_database_url("sqlite") == "sqlite:///./data/affin.db"
    assert build_database_url("sqlite", sqlite_path="D:/data/x.db") == "sqlite:///D:/data/x.db"
    assert build_database_url("sqlite", name="./data/other.db") == "sqlite:///./data/other.db"


def test_mysql_defaults_and_password_encoding():
    url = build_database_url(
        "mysql", host="127.0.0.1", name="affin", user="root", password="p@ss:word#1"
    )
    assert url.startswith("mysql+pymysql://root:")
    assert f":{DEFAULT_PORTS['mysql']}/affin?charset=utf8mb4" in url
    # 密码必须 URL 编码，不能把 @ : # 原样带进连接串
    assert "p%40ss%3Aword%231" in url
    assert "p@ss" not in url


def test_postgresql_defaults():
    url = build_database_url(
        "postgresql", host="db.local", name="affin", user="app", password="x"
    )
    assert url == "postgresql+psycopg://app:x@db.local:5432/affin"


def test_custom_port_is_respected():
    url = build_database_url(
        "mysql", host="h", port=13306, name="a", user="u", password="p"
    )
    assert ":13306/a" in url


def test_missing_remote_fields_raise():
    with pytest.raises(ValueError):
        build_database_url("mysql", host="", name="affin", user="root")
    with pytest.raises(ValueError):
        build_database_url("postgresql", host="h", name="", user="root")
    with pytest.raises(ValueError):
        build_database_url("mysql", host="h", name="affin", user="")


def test_unsupported_backend_raises():
    with pytest.raises(ValueError):
        build_database_url("oracle", host="h", name="a", user="u")


def test_mask_hides_password_only():
    assert mask_url("mysql+pymysql://root:secret@h:3306/db") == (
        "mysql+pymysql://root:******@h:3306/db"
    )
    assert mask_url("sqlite:///./data/affin.db") == "sqlite:///./data/affin.db"


def test_detect_kind():
    assert detect_kind("sqlite:///x.db") == "sqlite"
    assert detect_kind("mysql+pymysql://u:p@h/db") == "mysql"
    assert detect_kind("postgresql+psycopg://u:p@h/db") == "postgresql"
    assert detect_kind("oracle://x") == "other"


def test_missing_fields_helper():
    assert missing_fields("sqlite", "", "", "") == ()
    assert set(missing_fields("mysql", "", "affin", "root")) == {"host"}
