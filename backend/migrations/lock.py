"""跨进程迁移锁。

为什么需要:
    public(8848) 与 admin(8849) 是两个独立进程，开机时同时启动、同时跑迁移。
    在空库上并发执行 ``CREATE TABLE`` + ``INSERT ... ON CONFLICT`` 会撞车：
    一个进程刚建好表、唯一约束还没建出来，另一个进程的 ON CONFLICT 就报
    ``does not match any PRIMARY KEY or UNIQUE constraint``，服务直接启动失败
    （systemd 重启一次才恢复）。

做法:
    用文件锁把「跑迁移」这段临界区串起来。后到的进程等前一个跑完，
    再读 ``schema_migrations`` 发现已是最新，直接跳过。

实现:
    POSIX 用 ``fcntl.flock``，Windows 用 ``msvcrt.locking``；
    锁文件对 SQLite 放在库文件旁边，对远端库放在系统临时目录（按连接串哈希命名）。
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

_logger = logging.getLogger("migrations.lock")

try:  # POSIX
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt

from app.config import Settings


def _lock_path(settings: Settings) -> Path:
    """锁文件位置：SQLite 挨着库文件，其它后端按连接串哈希放临时目录。"""
    sqlite_path = settings.sqlite_path
    if sqlite_path is not None:
        return sqlite_path.with_name(sqlite_path.name + ".migrate.lock")
    digest = hashlib.sha1(settings.database_url.encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"affin-migrate-{digest}.lock"


def _try_lock(fd: int) -> None:
    """非阻塞加锁；已被占用时抛 OSError。"""
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


def _unlock(fd: int) -> None:
    """释放锁（异常吞掉：进程退出时系统也会回收）。"""
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextmanager
def migration_lock(settings: Settings, timeout: float = 600.0) -> Iterator[None]:
    """获取迁移锁，退出时自动释放。

    Args:
        settings: 当前配置（决定锁文件位置）。
        timeout: 最长等待秒数；超时抛 TimeoutError（说明另一个进程卡住了）。
            默认 10 分钟：大表重建 + VACUUM 等结构性迁移可能耗时数分钟，
            另一个进程启动时应等待而不是 120 秒就失败退出。

    Yields:
        None

    Raises:
        TimeoutError: 等待超过 ``timeout`` 秒仍未拿到锁。
    """
    path = _lock_path(settings)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 目录不可写时退化为无锁执行：迁移本身幂等，比直接启动失败好
        yield
        return

    fd: Optional[int] = None
    acquired = False
    deadline = time.monotonic() + timeout
    try:
        try:
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as exc:
            # 锁文件建不出来（目录 ACL、只读临时目录、Windows 并发创建）也不能
            # 让服务起不来：迁移本身幂等，退化为无锁执行。
            _logger.warning("迁移锁文件不可用（%s），退化为无锁迁移：%s", path, exc)
            yield
            return
        while True:
            try:
                _try_lock(fd)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"等待迁移锁超时（{timeout:.0f}s）：{path}")
                time.sleep(0.2)
        yield
    finally:
        if fd is not None:
            if acquired:
                _unlock(fd)
            os.close(fd)
