"""后端程序快捷启停接口（仅管理端口 + 管理员可用）。

安全约束：
    - 路由只挂载在 ACCESS_MODE=admin 的进程，且每个接口都过 require_admin。
    - action 由 Pydantic 字面量限定为 restart/stop/start，绝不接受任意命令。
    - 执行的脚本路径是后端按 PROJECT_ROOT 拼出的固定值，前端无法影响。
    - 用 subprocess.Popen 异步拉起脚本，接口立即返回，不阻塞 HTTP 连接。
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Request

from app.config import PROJECT_ROOT
from app.deps import Container, get_request_id, get_session
from app.dto.access import ServiceControlRequest, ServiceControlResponse
from app.errors import ErrorCode

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/admin/service", tags=["service-control"])

#: 重启由独立脚本经计划任务权威完成：Task Scheduler 服务重新托管两个实例，
#: 进程生命周期与 HTTP 请求彻底解耦，避免作业对象连带清理新进程。
_RESTART_SCRIPT = PROJECT_ROOT / "scripts" / "restart-task.ps1"


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": ErrorCode.OK.value, "message": "success", "data": data, "requestId": request_id}


def _require_admin(request: Request, session=Depends(get_session)):
    container: Container = request.app.state.container
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    return container.access_service.require_admin(session, token)


@router.post("/control", summary="快捷启停后端程序")
def control_service(
    payload: ServiceControlRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    """经计划任务权威启停服务，异步下发后立即返回。

    执行链：HTTP 工作线程 → PowerShell → WMI(Win32_Process.Create) → 独立脚本
    → Stop/Start-ScheduledTask → Task Scheduler 服务重新托管两个实例。
    WMI 创建的脚本父进程是系统服务，不在 admin 的作业对象内，
    因此 Stop-ScheduledTask 停掉 admin 后它仍能继续把任务重新拉起。
    """
    if not _RESTART_SCRIPT.exists():
        return _ok(ServiceControlResponse(
            action=payload.action, accepted=False,
            message="重启脚本不存在，请检查安装完整性",
        ).model_dump(), request_id)

    # CommandLine 里的路径用双引号包裹（项目路径当前无空格，仍按规范带上）
    child = (
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'
        + str(_RESTART_SCRIPT) + '" -Action ' + payload.action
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
        accepted = True
        message = f"已下发 {payload.action} 指令，服务正在后台重启，请稍候刷新"
        logger.info("服务控制：action=%s via WMI→scheduled-task", payload.action)
    except OSError as exc:
        accepted = False
        message = f"下发指令失败：{exc}"
        logger.warning("服务控制失败 action=%s err=%s", payload.action, exc)

    return _ok(ServiceControlResponse(
        action=payload.action, accepted=accepted, message=message,
    ).model_dump(), request_id)
