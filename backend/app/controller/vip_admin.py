"""管理员侧 VIP 管理接口（仅挂载在 8849 管理端口）。

与 vip_public 的分工:
    - 这里做「管理」：建号、改配额、限定模型范围、启停、删除、看实时统计；
    - 那里做「自助」：VIP 自己登录、看自己的额度、调 AI。
    两组路由分别挂载，普通端口 8848 上 /admin/** 路径根本不存在（404）。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.controller.access import _require_admin
from app.deps import Container, get_request_id, get_session
from app.dto.vip import (
    VipModelScopeUpdate,
    VipModelToggle,
    VipQuotaUpdate,
    VipUserCreate,
    VipUserUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["vip-admin"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


@router.get("/admin/vip-users", summary="VIP 用户列表（含今日/累计用量）")
def list_vip_users(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok([u.model_dump() for u in container.vip_service.list_users(session)], request_id)


@router.post("/admin/vip-users", summary="新建 VIP 用户")
def create_vip_user(
    payload: VipUserCreate,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.create_user(
            session, payload.username, payload.password, payload.displayName,
            payload.quotaTotal, payload.quotaDaily, payload.note, payload.models,
        ).model_dump(),
        request_id,
    )


@router.patch("/admin/vip-users/{vip_user_id}", summary="修改 VIP 用户")
def update_vip_user(
    payload: VipUserUpdate,
    vip_user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.update_user(
            session, vip_user_id,
            display_name=payload.displayName, password=payload.password,
            enabled=payload.enabled, quota_total=payload.quotaTotal,
            quota_daily=payload.quotaDaily, note=payload.note,
        ).model_dump(),
        request_id,
    )


@router.delete("/admin/vip-users/{vip_user_id}", summary="删除 VIP 用户")
def delete_vip_user(
    vip_user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    container.vip_service.delete_user(session, vip_user_id)
    return _ok({"deleted": vip_user_id}, request_id)


@router.put("/admin/vip-users/{vip_user_id}/quota", summary="设置调用次数上限")
def set_vip_quota(
    payload: VipQuotaUpdate,
    vip_user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.set_quota(
            session, vip_user_id, payload.quotaTotal, payload.quotaDaily, payload.resetUsed,
        ).model_dump(),
        request_id,
    )


@router.put("/admin/vip-users/{vip_user_id}/models", summary="设置可用模型范围")
def set_vip_models(
    payload: VipModelScopeUpdate,
    vip_user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.set_models(session, vip_user_id, payload.models).model_dump(),
        request_id,
    )


@router.get("/admin/vip-users/{vip_user_id}/usage", summary="单个 VIP 的实时用量与最近调用")
def get_vip_usage(
    vip_user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.vip_service.usage(session, vip_user_id, recent_limit=20).model_dump(),
        request_id,
    )


@router.get("/admin/vip-models", summary="AI 模型目录")
def list_models(
    vipUserId: Optional[int] = Query(default=None, ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        [m.model_dump() for m in container.vip_service.catalog(session, vipUserId)], request_id
    )


@router.put("/admin/vip-models/{model_key}", summary="启用/停用某个模型")
def toggle_model(
    payload: VipModelToggle = Body(...),
    model_key: str = Path(..., min_length=1, max_length=64),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        [m.model_dump() for m in container.vip_service.set_model_enabled(
            session, model_key, payload.enabled
        )],
        request_id,
    )
