"""当前生效配置接口（双端口共用，AI 分析分支）。

普通端口 8848 必须能拿到"按 USER 角色裁剪后的模块/功能配置"，
以便隐藏被管理员关掉的菜单；但绝不能暴露任何管理接口。
因此把只读的 /access/effective 单独成组，两种模式都挂载。
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.deps import Container, get_request_id, get_session
from app.errors import ErrorCode

router = APIRouter(prefix="/api/v1", tags=["access-control"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": ErrorCode.OK.value, "message": "success", "data": data, "requestId": request_id}


@router.get("/access/effective", summary="当前生效的模块权限与功能开关")
def effective_config(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """普通用户无需登录；仅管理端口会识别管理员令牌。

    普通端口上 deps.is_admin_mode 为 False，读取的令牌恒为 None，
    因此这里返回的永远是 USER 视角的裁后配置。
    """
    container: Container = request.app.state.container
    token = None
    if getattr(request.app.state, "access_mode", "public") == "admin":
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    return _ok(container.access_service.effective_config(session, token), request_id)
