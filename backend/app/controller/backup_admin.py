"""配置导入导出与备份管理接口（仅挂载在 8849 管理端口）。

安全:
    - 全部接口要求管理员令牌；
    - 配置导出默认含密钥，但**不回显**到页面：返回内容由前端触发下载后即丢弃；
    - 备份设置里的远程密码只写不回读，出参仅 ``hasPassword``；
    - 恢复数据库需要 ``confirm=RESTORE``，防误触。
"""

from __future__ import annotations

import base64
import binascii
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import FileResponse

from app.controller.access import _require_admin
from app.deps import Container, get_request_id, get_session
from app.dto.backup import (
    BackupSettingsRequest,
    BackupTestRequest,
    ConfigExportRequest,
    ConfigImportRequest,
    RestoreRequest,
)
from app.errors import InvalidParamError
from app.service.config_snapshot import ConfigFormatError

router = APIRouter(prefix="/api/v1", tags=["backup-admin"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


def _container(request: Request) -> Container:
    return request.app.state.container


# --------------------------------------------------------------------------- 配置


@router.post("/admin/config/export", summary="导出应用配置")
def export_config(
    request: Request,
    payload: ConfigExportRequest = Body(default_factory=ConfigExportRequest),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
    session=Depends(get_session),
) -> Dict[str, Any]:
    """生成配置 JSON；前端收到后立即落盘为文件。"""
    container = _container(request)
    envelope = container.config_snapshot_service.export(
        session, include_secrets=payload.includeSecrets, passphrase=payload.passphrase
    )
    name = "affin-config-encrypted.json" if payload.passphrase else "affin-config.json"
    return _ok({"fileName": name, "config": envelope}, request_id)


@router.post("/admin/config/preview", summary="预览配置导入影响")
def preview_config(
    request: Request,
    payload: ConfigImportRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
    session=Depends(get_session),
) -> Dict[str, Any]:
    """只比对，不写任何数据。"""
    container = _container(request)
    try:
        data = container.config_snapshot_service.preview(
            session, payload.config, payload.passphrase
        )
    except ConfigFormatError as exc:
        raise InvalidParamError(str(exc)) from exc
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)


@router.post("/admin/config/import", summary="导入应用配置")
def import_config(
    request: Request,
    payload: ConfigImportRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
    session=Depends(get_session),
) -> Dict[str, Any]:
    """写入 .env 与数据库；返回 restartRequired。"""
    container = _container(request)
    try:
        data = container.config_snapshot_service.import_config(
            session, payload.config, payload.passphrase, payload.mode
        )
    except ConfigFormatError as exc:
        raise InvalidParamError(str(exc)) from exc
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)


# --------------------------------------------------------------------------- 备份


@router.get("/admin/backup/settings", summary="读取自动备份配置")
def get_backup_settings(
    request: Request,
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    return _ok(_container(request).backup_service.view(), request_id)


@router.put("/admin/backup/settings", summary="保存自动备份配置")
def save_backup_settings(
    request: Request,
    payload: BackupSettingsRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    try:
        data = _container(request).backup_service.save(payload)
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)


@router.post("/admin/backup/test", summary="测试备份目标")
def test_backup_target(
    request: Request,
    payload: BackupTestRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    return _ok(_container(request).backup_service.test(payload), request_id)


@router.post("/admin/backup/run", summary="立即备份")
def run_backup(
    request: Request,
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    try:
        data = _container(request).backup_service.run("manual")
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)


@router.get("/admin/backup/records", summary="备份历史")
def list_backup_records(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    return _ok({"records": _container(request).backup_service.records(limit)}, request_id)


@router.get("/admin/backup/download/{record_id}", summary="下载本地备份包")
def download_backup(
    request: Request,
    record_id: int,
    _admin=Depends(_require_admin),
):
    try:
        path = _container(request).backup_service.download_path(record_id)
    except ValueError as exc:
        raise InvalidParamError(str(exc)) from exc
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.post("/admin/backup/restore", summary="从备份包恢复")
def restore_backup(
    request: Request,
    payload: RestoreRequest = Body(...),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    try:
        raw = base64.b64decode(payload.contentBase64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidParamError("备份包不是合法的 base64 内容") from exc
    if len(raw) > 512 * 1024 * 1024:
        raise InvalidParamError("备份包过大（>512MB），请直接在服务器上恢复")
    try:
        data = _container(request).backup_service.restore(raw, payload.scope, payload.confirm)
    except (ValueError, KeyError) as exc:
        raise InvalidParamError(str(exc)) from exc
    return _ok(data, request_id)
