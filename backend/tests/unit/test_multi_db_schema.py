"""多数据库支持：ORM 建表在 MySQL / PostgreSQL 方言下的可用性，以及种子初始化。

本机没有 MySQL/PG 实例，这里做两件不依赖网络的事：
1. 用真实方言编译器把每张表编译成 DDL，确保没有 SQLite 专有语法残留；
2. 在临时 SQLite 上跑 ``_init_non_sqlite``，验证建表 + 种子 + 幂等逻辑本身正确
   （该函数只走 SQLAlchemy ORM，不依赖具体方言）。
"""

from __future__ import annotations

from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateIndex, CreateTable

from app.domain.models import Base, FeatureFlagRow, VipModelRow
from migrations.migrate import DEFAULT_FEATURE_FLAGS, _init_non_sqlite, _iter_migration_files


def test_all_tables_compile_for_mysql() -> None:
    dialect = mysql.dialect()
    for table in Base.metadata.sorted_tables:
        sql = str(CreateTable(table).compile(dialect=dialect))
        assert "CREATE TABLE" in sql
        assert "AUTOINCREMENT" not in sql.upper(), f"{table.name} 残留 SQLite AUTOINCREMENT"
        for index in table.indexes:
            assert "CREATE INDEX" in str(CreateIndex(index).compile(dialect=dialect))


def test_all_tables_compile_for_postgresql() -> None:
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        sql = str(CreateTable(table).compile(dialect=dialect))
        assert "CREATE TABLE" in sql
        assert "AUTOINCREMENT" not in sql.upper()
        for index in table.indexes:
            assert "CREATE INDEX" in str(CreateIndex(index).compile(dialect=dialect))


def test_remote_schema_init_seeds_defaults(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'remote.db'}")
    applied = _init_non_sqlite(engine)
    files = _iter_migration_files()
    # 返回值只计「真正执行的数据类脚本」；结构类由 ORM 建表覆盖，只登记版本号
    assert applied >= 1
    assert applied < len(files)  # 至少有一部分是结构类

    with Session(engine) as session:
        flags = [row[0] for row in session.execute(select(FeatureFlagRow.feature_key))]
        models = [row[0] for row in session.execute(select(VipModelRow.model_key))]
        versions = {
            row[0]
            for row in session.execute(text("SELECT version FROM schema_migrations"))
        }
    # 无论执行还是跳过，每个脚本都要有版本记录，否则下次启动会重复处理
    assert versions == {p.stem for p in files}
    assert "021_band_cache_purge" in versions
    # 与 DEFAULT_FEATURE_FLAGS 对齐：新增模块补开关时不用再改这份断言
    assert set(flags) == {key for key, _name, _enabled in DEFAULT_FEATURE_FLAGS}
    assert set(models) == {"deepseek-chat", "qwen-plus", "glm-4-flash"}
    engine.dispose()


def test_remote_schema_init_is_idempotent(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'remote2.db'}")
    _init_non_sqlite(engine)
    _init_non_sqlite(engine)

    with Session(engine) as session:
        assert len(session.execute(select(FeatureFlagRow)).all()) == len(DEFAULT_FEATURE_FLAGS)
        assert len(session.execute(select(VipModelRow)).all()) == 3
    engine.dispose()


def test_bootstrap_ddl_uses_dialect_timestamp_type() -> None:
    """PostgreSQL 没有 DATETIME：建 schema_migrations 必须按方言换类型。"""
    from migrations.migrate import _bootstrap_sql

    pg_sql = _bootstrap_sql(create_engine("postgresql+psycopg://u:p@localhost:5432/db"))
    assert "TIMESTAMP" in pg_sql and "DATETIME" not in pg_sql.upper()

    mysql_sql = _bootstrap_sql(create_engine("mysql+pymysql://u:p@localhost:3306/db"))
    assert "DATETIME" in mysql_sql

    sqlite_sql = _bootstrap_sql(create_engine("sqlite://"))
    assert "DATETIME" in sqlite_sql

