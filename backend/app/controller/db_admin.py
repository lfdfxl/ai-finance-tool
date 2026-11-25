"""数据库连接管理接口（仅挂载在 8849 管理端口）。

安全:
    - 全部接口要求管理员令牌；
    - 出参不含明文密码，只有 hasPassword 与脱敏连接串；
    - 保存只写本地 backend/.env，重启后生效，不写入数据库。
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Request

from app.controller.access import _require_admin
from app.deps import Container, get_request_id
from app.dto.db_admin import DbConfigRequest
from app.errors import InvalidParamError

router = APIRouter(prefix="/api/v1", tags=["db-admin"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


@router.get("/admin/db-config", summary="当前数据库连接配置")
def get_db_config(
    request: Request,
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    """返回当前生效配置（脱敏）与待重启状态。"""
    container: Container = request.app.state.container
    return _ok(container.db_admin_service.describe(), request_id)


@router.post("/admin/db-test", summary="测试数据库连通性")
def test_db_config(
    request: Request,
    payload: DbConfigRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    """用提交的参数试连一次，不保存。"""
    container: Container = request.app.state.container
    return _ok(container.db_admin_service.test(payload), request_id)


@router.put("/admin/db-config", summary="保存数据库连接配置")
def save_db_config(
    request: Request,
    payload: DbConfigRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    """写入本地 .env；返回 restartRequired=true，需要重启服务生效。"""
    container: Container = request.app.state.container
    try:
        data = container.db_admin_service.save(payload)
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)
