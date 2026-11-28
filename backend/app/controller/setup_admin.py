"""首次运行初始化接口（仅管理端口）。

一旦系统里已有账号，``POST /setup/admin`` 固定 403；``GET /setup/status``
只暴露"有没有账号"，不含任何用户名或敏感信息。
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Request

from app.deps import Container, get_request_id, get_session
from app.dto.setup import SetupRequest

router = APIRouter(prefix="/api/v1", tags=["setup"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


def _container(request: Request) -> Container:
    return request.app.state.container


@router.get("/setup/status", summary="是否已完成初始化")
def setup_status(
    request: Request,
    request_id: str = Depends(get_request_id),
    session=Depends(get_session),
) -> Dict[str, Any]:
    """公开只读：管理页据此决定显示引导页还是登录页。"""
    return _ok(_container(request).setup_service.status(session), request_id)


@router.post("/setup/admin", summary="创建第一个管理员")
def setup_admin(
    request: Request,
    payload: SetupRequest = Body(...),
    request_id: str = Depends(get_request_id),
    session=Depends(get_session),
) -> Dict[str, Any]:
    """只在系统无任何账号时可用；创建成功后直接返回登录令牌。"""
    return _ok(_container(request).setup_service.initialize(session, payload), request_id)
