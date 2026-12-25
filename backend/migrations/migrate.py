"""数据库迁移执行器。

用途: 按文件名顺序执行 ``migrations/*.sql``，并在 ``schema_migrations``
      表中记录已应用版本，保证幂等与可追踪。
模块: migrations.migrate
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: sqlalchemy

用法:
    python -m migrations.migrate            # 应用到最新
    python -m migrations.migrate --status   # 查看已应用版本
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Iterable, List

from sqlalchemy import Engine, text

from app.config import get_settings
from app.db.session import build_engine
from migrations.lock import migration_lock

logger = logging.getLogger("migrations")

MIGRATIONS_DIR = Path(__file__).resolve().parent

_BOOTSTRAP_TEMPLATE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    VARCHAR(64) PRIMARY KEY,
    applied_at {ts} NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

#: 各后端的时间戳类型名；PostgreSQL 没有 DATETIME，必须用 TIMESTAMP
_TIMESTAMP_TYPES = {"postgresql": "TIMESTAMP"}


def _bootstrap_sql(engine: Engine) -> str:
    """按方言返回 ``schema_migrations`` 建表语句。

    Args:
        engine: 目标库引擎。

    Returns:
        可直接执行的 DDL。

    Note:
        MySQL / SQLite 用 ``DATETIME``，PostgreSQL 只认 ``TIMESTAMP``——
        写成 ``DATETIME`` 会直接报 ``type "datetime" does not exist``。
    """
    ts = _TIMESTAMP_TYPES.get(engine.dialect.name, "DATETIME")
    return _BOOTSTRAP_TEMPLATE.format(ts=ts)


def _iter_migration_files() -> List[Path]:
    """按名称升序返回迁移脚本列表。

    Returns:
        ``.sql`` 文件路径列表。
    """
    return sorted(p for p in MIGRATIONS_DIR.glob("*.sql") if p.is_file())


def _applied_versions(engine: Engine) -> set[str]:
    """读取已应用的版本集合。"""
    with engine.connect() as conn:
        conn.execute(text(_bootstrap_sql(engine)))
        conn.commit()
        rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    return {r[0] for r in rows}


def _apply(engine: Engine, path: Path) -> None:
    """应用单个迁移脚本（整体在一个事务内）。

    Args:
        engine: 数据库引擎。
        path: 脚本路径。

    Raises:
        RuntimeError: 脚本执行失败。
    """
    sql = path.read_text(encoding="utf-8")
    statements = _split_statements(sql)
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        # 不能用 ``INSERT OR REPLACE``：那是 SQLite 方言，MySQL/PG 会直接语法错误。
        # 先删后插在各后端都成立，且与「版本号唯一」的语义一致。
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version = :v"), {"v": path.stem}
        )
        conn.execute(
            text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": path.stem}
        )
    logger.info("已应用迁移 %s", path.name)


#: 只有这些关键词说明脚本改的是**结构**（SQLite 方言，非 SQLite 后端由 ORM 建表覆盖）。
_DDL_MARKERS = ("create table", "alter table", "create index", "rename to", "drop table")

#: 这些脚本在非 SQLite 后端无需执行、只登记版本号：
#: - 003_tencent_kline_source：操作对象已在 013 改名/停用；
#: - 019_market_permission：纯 ``INSERT OR IGNORE``（SQLite 方言）补 feature_flags，
#:   而 ``_init_non_sqlite`` 的 DEFAULT_FEATURE_FLAGS 已包含 market，无需重复执行。
_SQLITE_ONLY_MIGRATIONS = frozenset({"003_tencent_kline_source", "019_market_permission"})


def _is_ddl_migration(path: Path) -> bool:
    """判断脚本是否为「非 SQLite 后端不能直接执行」的结构类迁移。

    非 SQLite 后端用 ``create_all`` 建出当前最新结构，因此结构类脚本不需要也
    不能执行（AUTOINCREMENT / RENAME 等是 SQLite 专属方言）。纯数据类脚本
    （DELETE / INSERT / UPDATE）则必须真正执行，否则会静默丢失。

    Args:
        path: 迁移脚本路径。

    Returns:
        需要跳过执行、只登记版本号时返回 True。
    """
    if path.stem in _SQLITE_ONLY_MIGRATIONS:
        return True
    body = " ".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    ).lower()
    return any(marker in body for marker in _DDL_MARKERS)


def _split_statements(sql: str) -> Iterable[str]:
    """按分号切分 SQL 语句，跳过纯注释块。

    Args:
        sql: 原始脚本内容。

    Yields:
        非空且非纯注释的语句。
    """
    # 去掉行注释后按 ; 切分；本仓库脚本不含字符串字面量中的分号
    lines = []
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        lines.append(line)
    body = "\n".join(lines)
    for chunk in body.split(";"):
        stmt = chunk.strip()
        if stmt:
            yield stmt


#: 非 SQLite 后端首次初始化时写入的默认功能开关（与 014/015 迁移保持一致）
DEFAULT_FEATURE_FLAGS = [
    ("data_display", "现有数据展示页面", True),
    ("market", "大盘数据", True),
    ("finance", "财报数据", True),
    ("dividend", "股息率 / 利差", True),
    ("peer_compare", "同业对比", True),
    ("dca", "模拟定投", True),
    ("fund_compare", "基金对比", True),
    ("ai_app", "AI 应用（VIP）", True),
]

#: 非 SQLite 后端首次初始化时写入的默认 VIP 模型
DEFAULT_VIP_MODELS = [
    ("deepseek-chat", "DeepSeek 对话模型"),
    ("qwen-plus", "通义千问 Plus"),
    ("glm-4-flash", "智谱 GLM-4-Flash"),
]


def _assert_stock_valuation_schema_compatible(engine: Engine) -> None:
    """检测非 SQLite 已有库是否仍是旧的 ``stock_valuation_daily`` 结构。

    023 的结构+数据转换只支持 SQLite 执行；``create_all`` 不会 ALTER 已存在的
    旧表，若继续启动，ORM 查询 ``board_id`` 会报列不存在、旧数据也不会清理。
    因此初始化阶段直接 fail-fast，给出明确处理指引。

    Args:
        engine: 已完成 ``create_all`` 的目标库引擎。

    Raises:
        RuntimeError: 检测到旧版结构（缺 ``board_id`` 或仍含 ``board_name``）。
    """
    from sqlalchemy import inspect as sa_inspect

    cols = {c["name"] for c in sa_inspect(engine).get_columns("stock_valuation_daily")}
    required = {"code", "trade_date", "board_id", "pe_ttm", "pb_mrq", "total_mv"}
    if not required.issubset(cols) or "board_name" in cols:
        raise RuntimeError(
            "检测到旧版 stock_valuation_daily 表结构（缺少 board_id 或仍含 board_name）。"
            "023 紧凑化迁移只支持 SQLite 自动转换；请先在 SQLite 完成迁移后导出，"
            "或在 MySQL/PostgreSQL 新建空业务库后重新初始化（历史缓存不跨库迁移）。"
        )


def _init_non_sqlite(engine: Engine) -> int:
    """在 MySQL / PostgreSQL 上初始化 schema。

    现有 ``.sql`` 迁移多为 SQLite 方言（AUTOINCREMENT / RENAME / INSERT OR REPLACE），
    无法直接复用。对远端库采用：
    ① 以 ORM 模型为唯一权威，``Base.metadata.create_all`` 建出当前完整结构；
    ② 写入与 SQLite 迁移一致的种子数据（功能开关、默认模型）；
    ③ 逐脚本分类处理：结构类只登记版本号（结构已由 ① 覆盖），数据类
       （清缓存/改数据）真正执行，执行失败只告警、不登记，下次启动重试。
    ④ 若检测到旧版 ``stock_valuation_daily``（023 未转换），直接抛错拒绝启动，
       避免缺列报错或带着旧数据继续运行。

    Args:
        engine: 目标库引擎。

    Returns:
        本次实际执行成功的数据类迁移数量。
    """
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.domain.models import Base, FeatureFlagRow, VipModelRow, utcnow

    Base.metadata.create_all(engine)
    _assert_stock_valuation_schema_compatible(engine)

    with Session(engine) as session:
        existing_flags = {row[0] for row in session.execute(select(FeatureFlagRow.feature_key))}
        for key, name, enabled in DEFAULT_FEATURE_FLAGS:
            if key not in existing_flags:
                session.add(FeatureFlagRow(
                    feature_key=key, name=name, enabled=enabled, updated_at=utcnow(),
                ))
        existing_models = {row[0] for row in session.execute(select(VipModelRow.model_key))}
        for key, name in DEFAULT_VIP_MODELS:
            if key not in existing_models:
                session.add(VipModelRow(
                    model_key=key, name=name, provider="openai-compatible",
                    provider_id=0, upstream_model=key,
                ))
        session.commit()

    files = _iter_migration_files()
    applied = 0
    skipped: List[str] = []
    failed: List[str] = []
    with engine.begin() as conn:
        conn.execute(text(_bootstrap_sql(engine)))
    for path in files:
        with engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM schema_migrations WHERE version = :v"), {"v": path.stem}
            ).first()
        if exists is not None:
            continue
        if _is_ddl_migration(path):
            # 结构类：create_all 已经建出最新结构，这里只登记版本号。
            # 不能执行 —— 脚本里是 AUTOINCREMENT / RENAME 等 SQLite 专属写法。
            with engine.begin() as conn:
                conn.execute(
                    text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": path.stem}
                )
            skipped.append(path.name)
            continue
        # 数据类（清缓存、改数据）：必须真跑一遍，否则切库后这些修数逻辑永久丢失
        try:
            _apply(engine, path)
            applied += 1
        except Exception as exc:  # noqa: BLE001 - 单个脚本失败不该拦住启动
            logger.warning("非 SQLite 后端执行数据迁移 %s 失败（已保留待应用状态）：%s",
                           path.name, exc)
            failed.append(path.name)
    logger.info(
        "非 SQLite 后端初始化完成：%d 张表 + 默认种子；结构类登记 %d 个，数据类执行 %d 个",
        len(Base.metadata.tables), len(skipped), applied,
    )
    if skipped:
        logger.debug("按 ORM 结构跳过：%s", ", ".join(skipped))
    if failed:
        logger.warning("以下数据迁移未成功执行，切库前请人工确认：%s", ", ".join(failed))
    return applied


def _reclaim_sqlite_space(engine: Engine) -> None:
    """结构重建后回收 SQLite 空闲页（VACUUM 不能在事务块内执行）。

    仅当空闲页不少于 1024 页且占比达到 10% 时执行：小库/测试库没有整库
    重写的必要。``VACUUM`` 失败只告警不阻断启动——服务能跑比立刻瘦身重要，
    磁盘紧张时可稍后手工重试。

    Args:
        engine: 目标库引擎（仅 SQLite 生效）。
    """
    if engine.dialect.name != "sqlite":
        return
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            freelist = int(conn.execute(text("PRAGMA freelist_count")).scalar() or 0)
            pages = int(conn.execute(text("PRAGMA page_count")).scalar() or 0)
            if pages <= 0 or freelist < 1024 or freelist * 100 < pages * 10:
                return
            logger.info("回收 SQLite 空闲页：freelist=%s/%s，开始 VACUUM", freelist, pages)
            conn.exec_driver_sql("VACUUM")
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
            after = int(conn.execute(text("PRAGMA page_count")).scalar() or 0)
            logger.info("VACUUM 完成：page_count %s -> %s", pages, after)
    except Exception as exc:  # noqa: BLE001 - 空间回收失败不影响迁移结果与服务启动
        logger.warning("VACUUM 回收 SQLite 空间失败（可稍后重试）：%s", exc)


def run_migrations(database_url: str | None = None, status_only: bool = False) -> int:
    """执行迁移。

    Args:
        database_url: 覆盖配置中的连接串（测试用）。
        status_only: 仅打印状态，不执行迁移。

    Returns:
        本次应用的迁移数量。

    Example:
        >>> run_migrations()  # doctest: +SKIP
        1
    """
    settings = get_settings()
    if database_url:
        settings = settings.model_copy(update={"database_url": database_url})
    engine = build_engine(settings)

    try:
        # public / admin 两个进程可能同时启动：串行化迁移，避免空库上并发建表打架
        with migration_lock(settings):
            files = _iter_migration_files()
            if not settings.database_url.startswith("sqlite"):
                if status_only:
                    print(f"[非 SQLite] {settings.masked_database_url}：ORM 建表 + 种子初始化")
                    return 0
                return _init_non_sqlite(engine)

            applied = _applied_versions(engine)

            if status_only:
                for path in files:
                    mark = "已应用" if path.stem in applied else "待应用"
                    print(f"[{mark}] {path.name}")
                return 0

            count = 0
            for path in files:
                if path.stem in applied:
                    logger.debug("跳过已应用迁移 %s", path.name)
                    continue
                _apply(engine, path)
                count += 1
            if count:
                _reclaim_sqlite_space(engine)
            if count == 0:
                logger.info("数据库已是最新，无需迁移")
            return count
    finally:
        # 迁移用的引擎是一次性的：不释放会一直占着远端库连接，
        # 切换到 MySQL/PG 时还可能阻塞 DROP DATABASE / 主库维护。
        engine.dispose()


def main(argv: List[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="执行数据库迁移")
    parser.add_argument("--status", action="store_true", help="仅查看迁移状态")
    parser.add_argument("--database-url", default=None, help="覆盖 DATABASE_URL")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    n = run_migrations(args.database_url, args.status)
    if not args.status:
        print(f"迁移完成，本次应用 {n} 个脚本。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
