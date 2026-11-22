"""VIP 自助接口（双端口共用，AI 分析分支）。

为什么单独成组:
    VIP 用户是在 **8848 普通用户页**上使用 AI 应用的，而 8848 端口的策略是
    「忽略一切令牌、按匿名 USER 处理」。若把 VIP 接口放进管理路由，普通端口
    根本不存在这些路径。因此这里单独成组、两种模式都挂载。

安全边界:
    - 只认 ``typ=vip`` 的令牌；管理员令牌在此无效（返回 401）。
    - 本组接口只能读写「自己的」数据，不提供任何跨用户查询，更没有管理动作。
    - 令牌仅用于解锁 VIP 自助能力，不会提升普通页面的模块权限。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.deps import Container, get_request_id, get_session
from app.dto.vip import VipChatRequest, VipLoginRequest
from app.errors import UnauthorizedError

router = APIRouter(prefix="/api/v1/vip", tags=["vip"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


def _vip_token(request: Request) -> Optional[str]:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


@router.post("/auth/login", summary="VIP 登录")
def vip_login(
    payload: VipLoginRequest,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.login(session, payload.username, payload.password).model_dump(),
        request_id,
    )


@router.get("/auth/me", summary="VIP 当前身份与剩余额度")
def vip_me(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    user = container.vip_service.current(session, _vip_token(request))
    if user is None:
        raise UnauthorizedError("未登录或登录已过期")
    return _ok(container.vip_service.self_view(session, user), request_id)


@router.get("/usage", summary="我的调用统计")
def vip_usage(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    user = container.vip_service.require_vip(session, _vip_token(request))
    return _ok(
        container.vip_service.usage(session, user.id, recent_limit=20).model_dump(), request_id
    )


@router.post("/ai/chat", summary="调用 AI（受配额与模型范围限制）")
def vip_chat(
    payload: VipChatRequest,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    user = container.vip_service.require_vip(session, _vip_token(request))
    messages = [{"role": m.role, "content": m.content} for m in payload.messages]
    return _ok(
        container.vip_service.chat(session, user, payload.model, messages).model_dump(),
        request_id,
    )
