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

logger = logging.getLogger("migrations")

MIGRATIONS_DIR = Path(__file__).resolve().parent

_BOOTSTRAP = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    VARCHAR(64) PRIMARY KEY,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _iter_migration_files() -> List[Path]:
    """按名称升序返回迁移脚本列表。

    Returns:
        ``.sql`` 文件路径列表。
    """
    return sorted(p for p in MIGRATIONS_DIR.glob("*.sql") if p.is_file())


def _applied_versions(engine: Engine) -> set[str]:
    """读取已应用的版本集合。"""
    with engine.connect() as conn:
        conn.execute(text(_BOOTSTRAP))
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
        conn.execute(
            text("INSERT OR REPLACE INTO schema_migrations (version) VALUES (:v)"),
            {"v": path.stem},
        )
    logger.info("已应用迁移 %s", path.name)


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

    applied = _applied_versions(engine)
    files = _iter_migration_files()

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
    if count == 0:
        logger.info("数据库已是最新，无需迁移")
    return count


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
