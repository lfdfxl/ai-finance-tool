"""后端程序快捷启停接口（仅管理端口 + 管理员可用）。

安全约束：
    - 路由只挂载在 ACCESS_MODE=admin 的进程，且每个接口都过 require_admin。
    - action 由 Pydantic 字面量限定为 restart/stop/start，绝不接受任意命令。
    - 执行的脚本路径是后端按 PROJECT_ROOT 拼出的固定值，前端无法影响。
    - 用 subprocess.Popen 异步拉起，接口立即返回，不阻塞 HTTP 连接。

平台差异（2026-11-27 多平台适配）：
    Windows：HTTP 线程 → PowerShell → WMI(Win32_Process.Create) → restart-task.ps1
             → 计划任务服务重新托管两个实例。WMI 创建的进程父级是系统服务，
             不在 admin 的作业对象内，所以 admin 被停掉后它仍能继续拉起。
    Linux  ：HTTP 线程 → subprocess.Popen(start_new_session=True) → ./restart.sh
             用 setsid 语义脱离会话与进程组，admin 自己被 SIGTERM 不会连带
             打断重启流程；脚本内部再按 public -> admin 顺序重拉。
             若当前进程由 systemd 拉起（存在 INVOCATION_ID），改走 systemctl，
             因为此时手动 kill 会被 Restart=always 立刻拉回来，两边会打架。
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Body, Depends, Request

from app.config import PROJECT_ROOT
from app.deps import Container, get_request_id, get_session
from app.dto.access import ServiceControlRequest, ServiceControlResponse
from app.errors import ErrorCode

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/service", tags=["service-control"])

_IS_WINDOWS = os.name == "nt"

#: Windows：重启由独立脚本经计划任务权威完成。
#: Task Scheduler 服务重新托管两个实例，进程生命周期与 HTTP 请求彻底解耦。
_RESTART_SCRIPT = PROJECT_ROOT / "scripts" / "restart-task.ps1"

#: Linux：三种 action 对应的固定入口脚本（前端无法影响路径）。
_LINUX_SCRIPTS: Dict[str, Path] = {
    "restart": PROJECT_ROOT / "restart.sh",
    "stop": PROJECT_ROOT / "stop.sh",
    "start": PROJECT_ROOT / "start.sh",
}

#: Linux 下 systemd 托管时对应的单元名
_SYSTEMD_UNITS = ("affin-public", "affin-admin")


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": ErrorCode.OK.value, "message": "success", "data": data, "requestId": request_id}


def _require_admin(request: Request, session=Depends(get_session)):
    container: Container = request.app.state.container
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    return container.access_service.require_admin(session, token)


def _systemd_managed() -> bool:
    """当前进程是否由 systemd 拉起。

    用环境变量判断而不是看 /proc/1，是因为容器与非 systemd 的 init 也可能
    存在 /run/systemd/system；而 INVOCATION_ID / JOURNAL_STREAM 只由 systemd 注入。
    """
    return bool(os.environ.get("INVOCATION_ID") or os.environ.get("JOURNAL_STREAM"))


def _linux_command(action: str) -> Optional[List[str]]:
    """拼出 Linux 下的启动命令；不可用时返回 None。"""
    if _systemd_managed():
        # systemd 场景：必须用 systemctl，否则 Restart=always 会把手动 kill
        # 掉的服务立刻拉回来，脚本再启动就撞端口。
        # 先试系统级单元，失败再试用户级（--user），覆盖两种安装方式。
        system_cmd = " ".join(["systemctl", action, *_SYSTEMD_UNITS])
        user_cmd = " ".join(["systemctl", "--user", action, *_SYSTEMD_UNITS])
        return ["sh", "-c", f"{system_cmd} || {user_cmd}"]

    script = _LINUX_SCRIPTS.get(action)
    if script is None or not script.exists():
        return None
    # 不依赖执行位：一律用 bash 解释，避免文件权限丢失导致静默失败
    return ["bash", str(script)]


def _dispatch_windows(action: str) -> Tuple[bool, str]:
    """Windows：经 WMI 创建脱离作业对象的进程，再由计划任务重托管服务。"""
    if not _RESTART_SCRIPT.exists():
        return False, "重启脚本不存在，请检查安装完整性"

    # CommandLine 里的路径用双引号包裹（项目路径当前无空格，仍按规范带上）
    child = (
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'
        + str(_RESTART_SCRIPT) + '" -Action ' + action
    )
    # 用 WMI 创建真正干活的进程：其父进程是 wmiprvse.exe（系统服务），
    # 不会随 admin 作业对象或 HTTP 请求结束而被清理。
    ps_command = (
        "$cl = '" + child.replace("'", "''") + "'; "
        "Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{CommandLine=$cl} | Out-Null"
    )
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-Command", ps_command],
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as exc:
        return False, f"下发指令失败：{exc}"

    logger.info("服务控制：action=%s via WMI→scheduled-task", action)
    return True, f"已下发 {action} 指令，服务正在后台重启，请稍候刷新"


def _dispatch_linux(action: str) -> Tuple[bool, str]:
    """Linux：以新会话拉起固定脚本 / systemctl，接口立即返回。"""
    argv = _linux_command(action)
    if argv is None:
        return False, "启动脚本不存在，请检查 install 完整性（restart.sh / stop.sh / start.sh）"

    # 输出落到 logs/service-control.log，便于回溯「按钮点了但没反应」这类问题；
    # 不能写 DEVNULL，否则失败原因彻底消失。
    log_path = PROJECT_ROOT / "logs" / "service-control.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(log_path, "ab") as log_file:
            subprocess.Popen(
                argv,
                cwd=str(PROJECT_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                close_fds=True,
                # 关键：新会话 + 新进程组。admin 自己被停掉时不会把子进程
                # 一起带走（等价于 shell 的 setsid），重启流程才能走完。
                start_new_session=True,
            )
    except OSError as exc:
        return False, f"下发指令失败：{exc}"

    mode = "systemd" if _systemd_managed() else "scripts"
    logger.info("服务控制：action=%s via %s (%s)", action, mode, " ".join(argv))
    return True, f"已下发 {action} 指令，服务正在后台重启，请稍候刷新"


@router.post("/control", summary="快捷启停后端程序")
def control_service(
    payload: ServiceControlRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    """异步下发启停指令后立即返回，不等待服务真正重启完成。

    Windows 走计划任务，Linux 走独立会话 + 脚本（systemd 托管时走 systemctl），
    两条路径都保证：admin 进程被停掉不会中断重启流程本身。
    """
    if _IS_WINDOWS:
        accepted, message = _dispatch_windows(payload.action)
    else:
        accepted, message = _dispatch_linux(payload.action)

    if not accepted:
        logger.warning("服务控制失败 action=%s msg=%s", payload.action, message)

    return _ok(ServiceControlResponse(
        action=payload.action, accepted=accepted, message=message,
    ).model_dump(), request_id)
