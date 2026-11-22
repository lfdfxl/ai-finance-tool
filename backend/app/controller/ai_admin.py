"""管理员侧大模型配置接口（仅挂载在 8849 管理端口）。

职责:
    厂商配置（地址/密钥/超时/启停）、连通性测试、拉取上游模型清单、
    模型目录维护（上下文窗口、思考强度、温度、最大输出、默认模型）。

安全:
    - 所有接口都要求管理员令牌（与 /admin/users 同一套校验）；
    - 出参不含明文密钥，只回显末四位；
    - 8848 端口不挂载本组路由，路径直接 404。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.controller.access import _require_admin
from app.deps import Container, get_request_id, get_session
from app.dto.ai import (
    BatchModelCreate,
    ChatTestRequest,
    ModelCreate,
    ModelUpdate,
    ProviderCreate,
    ProviderTestRequest,
    ProviderUpdate,
)

router = APIRouter(prefix="/api/v1", tags=["ai-admin"])


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


@router.get("/admin/ai-vendors", summary="内置大模型厂商预设")
def list_vendors(
    request: Request,
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok([v.model_dump() for v in container.ai_provider_service.vendors()], request_id)


@router.get("/admin/ai-providers", summary="已配置的厂商")
def list_providers(
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok([p.model_dump() for p in container.ai_provider_service.list_providers(session)],
               request_id)


@router.post("/admin/ai-providers", summary="新增厂商配置")
def create_provider(
    payload: ProviderCreate,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.ai_provider_service.create_provider(
            session,
            vendor=payload.vendor, name=payload.name, base_url=payload.baseUrl,
            api_key=payload.apiKey, timeout_seconds=payload.timeoutSeconds,
            is_local=payload.isLocal, enabled=payload.enabled,
        ).model_dump(),
        request_id,
    )


@router.patch("/admin/ai-providers/{provider_id}", summary="修改厂商配置")
def update_provider(
    payload: ProviderUpdate,
    provider_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.ai_provider_service.update_provider(
            session, provider_id,
            name=payload.name, base_url=payload.baseUrl, api_key=payload.apiKey,
            timeout_seconds=payload.timeoutSeconds, enabled=payload.enabled,
            is_local=payload.isLocal,
        ).model_dump(),
        request_id,
    )


@router.delete("/admin/ai-providers/{provider_id}", summary="删除厂商配置")
def delete_provider(
    provider_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    container.ai_provider_service.delete_provider(session, provider_id)
    return _ok({"deleted": provider_id}, request_id)


@router.post("/admin/ai-providers/test", summary="测试连接（可测未保存的表单）")
def test_provider(
    payload: ProviderTestRequest,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.ai_provider_service.test_provider(
            session, payload.baseUrl, payload.apiKey, payload.isLocal, payload.providerId,
        ).model_dump(),
        request_id,
    )


@router.get("/admin/ai-providers/{provider_id}/remote-models", summary="从厂商拉取模型清单")
def fetch_remote_models(
    provider_id: int = Path(..., ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(container.ai_provider_service.fetch_models(session, provider_id), request_id)


@router.get("/admin/ai-models", summary="模型目录")
def list_models(
    providerId: Optional[int] = Query(default=None, ge=1),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        [m.model_dump() for m in container.ai_provider_service.list_models(session, providerId)],
        request_id,
    )


@router.post("/admin/ai-models", summary="新增单个模型")
def create_model(
    payload: ModelCreate,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.ai_provider_service.create_model(
            session,
            provider_id=payload.providerId, upstream_model=payload.upstreamModel,
            display_name=payload.displayName, context_window=payload.contextWindow,
            reasoning=payload.reasoning, temperature=payload.temperature,
            max_tokens=payload.maxTokens, enabled=payload.enabled,
            is_default=payload.isDefault,
        ).model_dump(),
        request_id,
    )


@router.post("/admin/ai-models/batch", summary="批量导入模型（拉取后勾选）")
def batch_create_models(
    payload: BatchModelCreate,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        [m.model_dump() for m in container.ai_provider_service.batch_create(
            session, payload.providerId, payload.models, payload.contextWindow, payload.reasoning
        )],
        request_id,
    )


@router.patch("/admin/ai-models/{model_key}", summary="修改模型参数")
def update_model(
    payload: ModelUpdate,
    model_key: str = Path(..., min_length=1, max_length=64),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    return _ok(
        container.ai_provider_service.update_model(
            session, model_key,
            display_name=payload.displayName, context_window=payload.contextWindow,
            reasoning=payload.reasoning, temperature=payload.temperature,
            max_tokens=payload.maxTokens, enabled=payload.enabled,
            is_default=payload.isDefault,
        ).model_dump(),
        request_id,
    )


@router.delete("/admin/ai-models/{model_key}", summary="删除模型")
def delete_model(
    model_key: str = Path(..., min_length=1, max_length=64),
    request: Request = None,  # type: ignore[assignment]
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    container.ai_provider_service.delete_model(session, model_key)
    return _ok({"deleted": model_key}, request_id)


@router.post("/admin/ai-test-chat", summary="用已保存的配置做一次真实对话（不扣 VIP 配额）")
def test_chat(
    payload: ChatTestRequest,
    request: Request,
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
    _admin=Depends(_require_admin),
) -> Dict[str, Any]:
    container: Container = request.app.state.container
    messages = [{"role": m.role, "content": m.content} for m in payload.messages]
    return _ok(
        container.ai_provider_service.test_chat(session, payload.modelKey, messages).model_dump(),
        request_id,
    )
