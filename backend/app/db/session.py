"""数据库会话与引擎管理。

用途: 创建 SQLAlchemy 2.0 引擎、会话工厂，并开启 SQLite WAL 模式。
模块: db.session
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy, app.config
"""

from __future__ import annotations

import logging
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator, Optional

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def build_engine(settings: Optional[Settings] = None) -> Engine:
    """创建数据库引擎。

    对 SQLite 启用 WAL 与合理的忙等待，提升并发读性能；
    对其它数据库透传连接串。

    Args:
        settings: 配置对象，默认取全局单例。

    Returns:
        SQLAlchemy Engine。

    Example:
        >>> eng = build_engine()  # doctest: +SKIP
    """
    settings = settings or get_settings()
    settings.ensure_sqlite_dir()

    is_sqlite = settings.database_url.startswith("sqlite")
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if is_sqlite:
        # check_same_thread=False: FastAPI 线程池中复用连接
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        # 远端库（MySQL / PostgreSQL）：连接可能被服务端或防火墙按空闲时间回收，
        # 定期回收并保持 pre_ping，避免取到死连接。
        kwargs.update({"pool_size": 5, "max_overflow": 10, "pool_recycle": 1800})

    engine = create_engine(settings.database_url, **kwargs)

    if is_sqlite:
        _install_sqlite_pragmas(engine)
    return engine


def _install_sqlite_pragmas(engine: Engine) -> None:
    """为 SQLite 连接注册 PRAGMA：WAL / 外键 / 忙等待 / 同步级别。"""

    @event.listens_for(engine, "connect")
    def _set_pragma(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        cur = dbapi_conn.cursor()
        try:
            # 先给忙等待：public / admin 同时启动、新库同时建 WAL 时，
            # 切换 journal_mode 需要排他锁，直接执行可能立刻报
            # "attempt to write a readonly database" / "database is locked"。
            cur.execute("PRAGMA busy_timeout=30000")
            for attempt in range(5):
                try:
                    cur.execute("PRAGMA journal_mode=WAL")
                    row = cur.fetchone()
                    mode = str(row[0]).strip().lower() if row else ""
                except sqlite3.OperationalError as exc:
                    msg = str(exc).lower()
                    if attempt == 4 or ("locked" not in msg and "readonly" not in msg):
                        raise
                else:
                    if mode == "wal":
                        break
                    # 忙时 PRAGMA 可能不抛错而直接返回旧模式（如 delete），
                    # 需要检查返回值并重试，避免连接静默跑在回滚日志模式上。
                    if attempt == 4:
                        logger.warning(
                            "SQLite journal_mode 未能切换到 WAL（当前 %s），继续使用当前模式",
                            mode or "未知",
                        )
                time.sleep(0.1 * (attempt + 1))
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")
        finally:
            cur.close()


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """创建会话工厂。

    Args:
        engine: 数据库引擎。

    Returns:
        ``sessionmaker``，``expire_on_commit=False`` 便于提交后继续读取属性。

    Example:
        >>> factory = build_session_factory(build_engine())  # doctest: +SKIP
    """
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Database:
    """引擎 + 会话工厂的轻量容器。

    作为 FastAPI 依赖注入的载体，避免各层直接 import 全局单例。

    Attributes:
        engine: SQLAlchemy 引擎。
        session_factory: 会话工厂。
    """

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.engine = build_engine(self.settings)
        self.session_factory = build_session_factory(self.engine)

    def session(self) -> Session:
        """新建一个会话（调用方负责关闭）。"""
        return self.session_factory()

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """事务上下文：正常提交，异常回滚。

        Yields:
            Session: 已开启的会话。

        Example:
            >>> with db.transaction() as s:  # doctest: +SKIP
            ...     s.add(obj)
        """
        session = self.session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def healthcheck(self) -> bool:
        """探测数据库可用性。

        Returns:
            True 表示可执行一次 ``SELECT 1``。
        """
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:  # noqa: BLE001
            logger.exception("数据库健康检查失败")
            return False

    def dispose(self) -> None:
        """释放连接池。"""
        self.engine.dispose()
