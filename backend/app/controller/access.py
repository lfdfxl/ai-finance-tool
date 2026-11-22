"""管理员登录与访问控制接口（AI 分析分支）。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.deps import Container, get_container, get_request_id, get_session
from app.dto.access import (
    FeatureFlagUpdate,
    LoginRequest,
    ModulePermissionResponse,
    ModulePermissionUpdate,
    UserCreate,
    UserUpdate,
)
from app.errors import UnauthorizedError

router = APIRouter(prefix="/api/v1", tags=["access-control"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


def _token(request: Request) -> Optional[str]:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def _require_admin(request: Request, session: Session = Depends(get_session)):
    container: Container = request.app.state.container
    return container.access_service.require_admin(session, _token(request))


@router.post("/auth/login", summary="管理员登录")
def login(
    payload: LoginRequest,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.access_service.login(session, payload.username, payload.password).model_dump(),
        request_id,
    )


@router.get("/access/effective", summary="当前生效的模块权限与功能开关")
def effective_config(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """普通用户无需登录；管理员带令牌时按 ADMIN 返回全部模块。"""
    container: Container = request.app.state.container
    return _ok(
        container.access_service.effective_config(session, _token(request)), request_id
    )


@router.get("/auth/me", summary="当前登录身份")
def me(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    row = container.access_service.current(session, _token(request))
    if row is None:
        raise UnauthorizedError("未登录或登录已过期")
    return _ok(container.access_service.to_current(row).model_dump(), request_id)


@router.get("/admin/users", summary="用户列表")
def list_users(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok([u.model_dump() for u in container.access_service.list_users(session)], request_id)


@router.post("/admin/users", summary="新建用户")
def create_user(
    payload: UserCreate,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.access_service.create_user(
            session, payload.username, payload.password, payload.role, payload.displayName
        ).model_dump(),
        request_id,
    )


@router.patch("/admin/users/{user_id}", summary="修改用户")
def update_user(
    payload: UserUpdate,
    user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.access_service.update_user(
            session, user_id,
            display_name=payload.displayName, role=payload.role,
            enabled=payload.enabled, password=payload.password,
            operator_id=admin.id,
        ).model_dump(),
        request_id,
    )


@router.delete("/admin/users/{user_id}", summary="删除用户")
def delete_user(
    user_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    container.access_service.delete_user(session, user_id, admin.id)
    return _ok({"deleted": user_id}, request_id)


@router.get("/admin/module-permissions", summary="读取角色模块权限")
def get_permissions(
    role: str = Query("USER", pattern="^(ADMIN|USER)$"),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.access_service.module_permissions(session, role).model_dump(), request_id
    )


@router.put("/admin/module-permissions", summary="保存角色模块权限")
def put_permissions(
    payload: ModulePermissionUpdate,
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    result: ModulePermissionResponse = container.access_service.set_module_permissions(
        session, payload.role, payload.items
    )
    return _ok(result.model_dump(), request_id)


@router.get("/admin/feature-flags", summary="读取功能开关")
def get_features(
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok([f.model_dump() for f in container.access_service.features(session)], request_id)


@router.put("/admin/feature-flags/{feature_key}", summary="切换功能开关")
def put_feature(
    payload: FeatureFlagUpdate = Body(...),
    feature_key: str = Path(..., min_length=1, max_length=64),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        [f.model_dump() for f in container.access_service.set_feature(
            session, feature_key, payload.enabled
        )],
        request_id,
    )
