"""自动备份的进程内调度器。

为什么不用 Windows 计划任务 / cron:
    - 本项目要求"不擅自改动宿主机设置"，注册系统级任务属于越界；
    - 备份需要读本进程的 ``.env`` 与数据库连接，进程内执行最直接。

行为:
    - 只在管理端口（ACCESS_MODE=admin）启动，避免 8848/8849 两个进程重复备份；
    - 每 30 秒检查一次是否到点，到点后在**线程**里执行（备份是阻塞 IO），
      不阻塞事件循环，接口照常响应；
    - 同一时刻只允许一个备份任务，避免慢速远端导致任务堆积；
    - 关机时取消协程，正在跑的备份会随线程结束（下次启动按 last_run_at 重算）。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from app.service.backup_service import BackupService

logger = logging.getLogger(__name__)


class BackupScheduler:
    """轻量定时器：轮询配置，按需触发备份。"""

    def __init__(self, service: BackupService, interval_seconds: float = 30.0) -> None:
        self.service = service
        self.interval = max(5.0, interval_seconds)
        self._task: Optional[asyncio.Task] = None
        self._stopping = asyncio.Event()
        self._running = False

    async def start(self) -> None:
        """启动后台任务（重复调用无副作用）。"""
        if self._task is not None:
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._loop(), name="backup-scheduler")
        logger.info("备份调度器已启动，间隔 %.0fs", self.interval)

    async def stop(self) -> None:
        """停止后台任务。"""
        self._stopping.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        logger.info("备份调度器已停止")

    async def _loop(self) -> None:
        while not self._stopping.is_set():
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self.interval)
                break
            except asyncio.TimeoutError:
                pass
            if self._running:
                continue
            try:
                due = await asyncio.to_thread(self.service.due)
            except Exception:  # noqa: BLE001 - 配置读失败不能让循环退出
                logger.exception("检查备份计划失败")
                continue
            if not due:
                continue
            self._running = True
            try:
                result = await asyncio.to_thread(self.service.run, "auto")
                logger.info("自动备份完成 status=%s", result.get("status"))
            except Exception:  # noqa: BLE001
                logger.exception("自动备份执行失败")
            finally:
                self._running = False
