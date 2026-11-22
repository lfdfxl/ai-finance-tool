"""大模型厂商与模型配置业务逻辑（AI 分析分支）。

关键约束:
    1. **密钥不落明文**：入库前经 ``secretbox.encrypt_secret`` 加密，出参只给末四位；
       更新时传空字符串视为"沿用原密钥"，避免管理员每改一次超时就要重填一遍 Key。
    2. **厂商白名单**：``vendor`` 必须是 ``domain.ai_vendors`` 里的预设之一，
       自定义/本地也走 ``custom`` / ``local`` 两个预设，杜绝任意字符串进库。
    3. **BaseURL 只收 http(s)**：管理员可以填内网/本机地址（本地部署就是如此），
       但必须显式带协议，避免 "192.168.1.9:11434" 这类无法拼接的写法。
    4. **删除厂商连带清模型与授权**：否则 vip_user_models 会留下指向不存在模型的
       授权行，VIP 侧出现"授权了但调不了"的幻觉。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.ai_vendors import VENDOR_MAP, vendor_options
from app.domain.models import AiProviderRow, VipModelRow
from app.dto.ai import (
    ChatTestResponse,
    ModelItem,
    ProviderItem,
    ProviderTestResponse,
    VendorOption,
)
from app.errors import DataSourceUnavailableError, InvalidParamError
from app.repository.vip_repo import AiProviderRepository, VipModelRepository
from app.service.ai_gateway import AiGateway, AiUpstreamError, ChatTarget
from app.util.secretbox import decrypt_secret, encrypt_secret, mask_secret

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: Optional[datetime]) -> str:
    return value.isoformat(timespec="seconds") if value else ""


class AiProviderService:
    """厂商配置、模型目录与连通性测试。"""

    def __init__(self, settings: Settings, gateway: AiGateway) -> None:
        self.settings = settings
        self.gateway = gateway

    # ------------------------------------------------------------------ 通用
    def vendors(self) -> List[VendorOption]:
        return [VendorOption(**v) for v in vendor_options()]

    @staticmethod
    def _check_base_url(raw: str) -> str:
        url = (raw or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise InvalidParamError("BaseURL 必须以 http:// 或 https:// 开头")
        if any(ch.isspace() for ch in url):
            raise InvalidParamError("BaseURL 不能包含空格")
        if len(url) > 255:
            raise InvalidParamError("BaseURL 过长")
        return url

    @staticmethod
    def _check_vendor(vendor: str) -> str:
        key = (vendor or "").strip().lower()
        if key not in VENDOR_MAP:
            raise InvalidParamError("未知厂商：" + str(vendor)[:32])
        return key

    def _item(self, row: AiProviderRow, model_count: int) -> ProviderItem:
        vendor = VENDOR_MAP.get(row.vendor, {})
        return ProviderItem(
            id=row.id,
            vendor=row.vendor,
            vendorLabel=str(vendor.get("label", row.vendor)),
            name=row.name,
            baseUrl=row.base_url,
            apiKeyHint=row.api_key_hint,
            hasApiKey=bool(row.api_key_enc),
            enabled=bool(row.enabled),
            isLocal=bool(row.is_local),
            timeoutSeconds=row.timeout_seconds,
            modelCount=model_count,
            createdAt=_iso(row.created_at),
        )

    def _key_of(self, row: AiProviderRow) -> str:
        """取出明文密钥；解密失败说明 AUTH_SECRET_KEY 变了或密文被改。"""
        plain = decrypt_secret(row.api_key_enc, self.settings.auth_secret_key)
        if plain is None:
            raise InvalidParamError("该厂商的密钥无法解密（应用密钥可能已更换），请重新填写 API Key")
        return plain

    # ------------------------------------------------------------------ 厂商
    def list_providers(self, session: Session) -> List[ProviderItem]:
        providers = AiProviderRepository(session).list()
        models = VipModelRepository(session).models()
        count: Dict[int, int] = {}
        for m in models:
            count[m.provider_id] = count.get(m.provider_id, 0) + 1
        return [self._item(p, count.get(p.id, 0)) for p in providers]

    def create_provider(
        self,
        session: Session,
        *,
        vendor: str,
        name: str,
        base_url: str,
        api_key: str,
        timeout_seconds: int,
        is_local: bool,
        enabled: bool,
    ) -> ProviderItem:
        vendor_key = self._check_vendor(vendor)
        url = self._check_base_url(base_url)
        label = str(VENDOR_MAP[vendor_key].get("label", vendor_key))
        clean_name = (name or label).strip()
        if any(p.name == clean_name for p in AiProviderRepository(session).list()):
            raise InvalidParamError("已存在同名配置，请换个名称以便区分")
        allow_empty_key = is_local or bool(VENDOR_MAP[vendor_key].get("isLocal"))
        if not api_key.strip() and not allow_empty_key:
            raise InvalidParamError("云厂商必须填写 API Key")
        row = AiProviderRepository(session).add(AiProviderRow(
            vendor=vendor_key,
            name=clean_name,
            base_url=url,
            api_key_enc=encrypt_secret(api_key.strip(), self.settings.auth_secret_key),
            api_key_hint=mask_secret(api_key.strip()),
            enabled=enabled,
            is_local=is_local or bool(VENDOR_MAP[vendor_key].get("isLocal")),
            timeout_seconds=timeout_seconds,
            extra_json="{}",
            created_at=_now(),
            updated_at=_now(),
        ))
        session.commit()
        return self._item(row, 0)

    def update_provider(
        self,
        session: Session,
        provider_id: int,
        *,
        name: Optional[str] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout_seconds: Optional[int] = None,
        enabled: Optional[bool] = None,
        is_local: Optional[bool] = None,
    ) -> ProviderItem:
        repo = AiProviderRepository(session)
        row = repo.get(provider_id)
        if row is None:
            raise InvalidParamError("厂商配置不存在")
        if name is not None and name.strip():
            if name.strip() != row.name and any(
                p.name == name.strip() and p.id != provider_id for p in repo.list()
            ):
                raise InvalidParamError("已存在同名配置")
            row.name = name.strip()
        if base_url is not None:
            row.base_url = self._check_base_url(base_url)
        if api_key:  # 空字符串 = 不修改
            row.api_key_enc = encrypt_secret(api_key.strip(), self.settings.auth_secret_key)
            row.api_key_hint = mask_secret(api_key.strip())
        if timeout_seconds is not None:
            row.timeout_seconds = timeout_seconds
        if enabled is not None:
            row.enabled = enabled
        if is_local is not None:
            row.is_local = is_local
        row.updated_at = _now()
        session.commit()
        models = VipModelRepository(session).by_provider(provider_id)
        return self._item(row, len(models))

    def delete_provider(self, session: Session, provider_id: int) -> None:
        repo = AiProviderRepository(session)
        row = repo.get(provider_id)
        if row is None:
            raise InvalidParamError("厂商配置不存在")
        models = VipModelRepository(session)
        for model in models.by_provider(provider_id):
            models.revoke_model(model.model_key)
            models.delete(model)
        repo.delete(row)
        session.commit()

    # ------------------------------------------------------------ 连通性测试
    def test_provider(
        self, session: Session, base_url: str, api_key: str, is_local: bool,
        provider_id: Optional[int],
    ) -> ProviderTestResponse:
        url = self._check_base_url(base_url)
        key = (api_key or "").strip()
        if not key and provider_id:
            row = AiProviderRepository(session).get(provider_id)
            if row is None:
                raise InvalidParamError("厂商配置不存在")
            key = self._key_of(row)
        if not key and not is_local:
            return ProviderTestResponse(ok=False, message="请先填写 API Key")
        try:
            models = self.gateway.list_models(url, key)
        except AiUpstreamError as exc:
            return ProviderTestResponse(ok=False, message=str(exc))
        return ProviderTestResponse(
            ok=True,
            message=f"连接成功，可访问 {len(models)} 个模型",
            models=models[:50],
        )

    def fetch_models(self, session: Session, provider_id: int) -> List[str]:
        """从厂商拉取模型清单（用于「拉取模型列表」按钮）。"""
        row = AiProviderRepository(session).get(provider_id)
        if row is None:
            raise InvalidParamError("厂商配置不存在")
        try:
            return self.gateway.list_models(row.base_url, self._key_of(row), timeout=row.timeout_seconds)
        except AiUpstreamError as exc:
            raise InvalidParamError(str(exc)) from exc

    # ------------------------------------------------------------------ 模型
    def _model_item(self, row: VipModelRow, provider_name: str) -> ModelItem:
        return ModelItem(
            modelKey=row.model_key,
            name=row.name,
            providerId=row.provider_id,
            providerName=provider_name,
            upstreamModel=row.upstream_model or row.model_key,
            contextWindow=row.context_window,
            reasoning=row.reasoning,  # type: ignore[arg-type]
            temperature=row.temperature,
            maxTokens=row.max_tokens,
            isDefault=bool(row.is_default),
            enabled=bool(row.enabled),
        )

    def list_models(self, session: Session, provider_id: Optional[int] = None) -> List[ModelItem]:
        providers = {p.id: p.name for p in AiProviderRepository(session).list()}
        models = VipModelRepository(session).models()
        return [
            self._model_item(m, providers.get(m.provider_id, "未绑定厂商"))
            for m in models
            if provider_id is None or m.provider_id == provider_id
        ]

    def _unique_key(self, session: Session, upstream: str, provider_id: int) -> str:
        """生成全局唯一的授权标识；与上游模型名解耦，避免跨厂商同名冲突。"""
        base = upstream.strip()[:64]
        repo = VipModelRepository(session)
        if repo.get(base) is None:
            return base
        key = f"{base}#{provider_id}"
        if repo.get(key) is None:
            return key
        for i in range(2, 50):
            candidate = f"{base}#{provider_id}-{i}"
            if repo.get(candidate) is None:
                return candidate
        raise InvalidParamError("同上游模型名过多，请先清理无用模型")

    def create_model(
        self,
        session: Session,
        *,
        provider_id: int,
        upstream_model: str,
        display_name: str,
        context_window: int,
        reasoning: str,
        temperature: Optional[float],
        max_tokens: int,
        enabled: bool,
        is_default: bool,
    ) -> ModelItem:
        provider = AiProviderRepository(session).get(provider_id)
        if provider is None:
            raise InvalidParamError("厂商配置不存在")
        upstream = upstream_model.strip()
        if not upstream:
            raise InvalidParamError("模型名不能为空")
        key = self._unique_key(session, upstream, provider_id)
        row = VipModelRepository(session).add(VipModelRow(
            model_key=key,
            name=(display_name or upstream)[:128],
            provider="openai-compatible",
            provider_id=provider_id,
            upstream_model=upstream[:128],
            context_window=context_window,
            reasoning=reasoning,
            temperature="" if temperature is None else str(temperature),
            max_tokens=max_tokens,
            is_default=is_default,
            enabled=enabled,
            sort_order=100,
            updated_at=_now(),
        ))
        if is_default:
            self._clear_default(session, provider_id, key)
        session.commit()
        return self._model_item(row, provider.name)

    def batch_create(
        self, session: Session, provider_id: int, models: Sequence[str],
        context_window: int, reasoning: str,
    ) -> List[ModelItem]:
        created: List[ModelItem] = []
        for upstream in models:
            try:
                created.append(self.create_model(
                    session, provider_id=provider_id, upstream_model=upstream,
                    display_name="", context_window=context_window, reasoning=reasoning,
                    temperature=None, max_tokens=0, enabled=True, is_default=False,
                ))
            except InvalidParamError:
                # 单个失败（重复/超长）不影响其它模型入库
                continue
        return created

    def update_model(
        self,
        session: Session,
        model_key: str,
        *,
        display_name: Optional[str] = None,
        context_window: Optional[int] = None,
        reasoning: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        enabled: Optional[bool] = None,
        is_default: Optional[bool] = None,
    ) -> ModelItem:
        repo = VipModelRepository(session)
        row = repo.get(model_key)
        if row is None:
            raise InvalidParamError("模型不存在")
        if display_name is not None:
            row.name = display_name[:128] or row.name
        if context_window is not None:
            row.context_window = context_window
        if reasoning is not None:
            row.reasoning = reasoning
        if temperature is not None:
            row.temperature = str(temperature)
        if max_tokens is not None:
            row.max_tokens = max_tokens
        if enabled is not None:
            row.enabled = enabled
        if is_default is not None:
            row.is_default = is_default
            if is_default:
                self._clear_default(session, row.provider_id, model_key)
        row.updated_at = _now()
        session.commit()
        provider = AiProviderRepository(session).get(row.provider_id)
        return self._model_item(row, provider.name if provider else "未绑定厂商")

    def _clear_default(self, session: Session, provider_id: int, keep_key: str) -> None:
        """同一厂商只保留一个默认模型。"""
        for other in VipModelRepository(session).by_provider(provider_id):
            if other.model_key != keep_key:
                other.is_default = False
        session.flush()

    def delete_model(self, session: Session, model_key: str) -> None:
        repo = VipModelRepository(session)
        row = repo.get(model_key)
        if row is None:
            raise InvalidParamError("模型不存在")
        repo.revoke_model(model_key)
        repo.delete(row)
        session.commit()

    # -------------------------------------------------------------- 运行时解析
    def resolve(self, model: VipModelRow, provider: AiProviderRow) -> ChatTarget:
        """把「模型 + 厂商」配置翻译成网关可直接使用的目标。"""
        return ChatTarget(
            base_url=provider.base_url,
            api_key=self._key_of(provider),
            vendor=provider.vendor,
            model_key=model.upstream_model or model.model_key,
            timeout=float(provider.timeout_seconds or 60),
            reasoning=model.reasoning or "off",
            temperature=float(model.temperature) if model.temperature else None,
            max_tokens=model.max_tokens or 0,
            context_window=model.context_window or 131072,
            is_local=bool(provider.is_local),
        )

    def has_usable(self, session: Session) -> bool:
        """是否至少有一个可用模型（VIP 侧据此提示"未配置"）。"""
        return bool(VipModelRepository(session).usable())

    # ------------------------------------------------------------ 管理员测试对话
    def test_chat(
        self, session: Session, model_key: str, messages: Sequence[Dict[str, str]]
    ) -> ChatTestResponse:
        """用已保存的配置发一次真实对话，确认模型可用。

        与 VIP 调用走同一条网关链路（同样的思考强度、上下文裁剪、超时），
        区别只是**不校验也不扣减任何配额**、不写调用流水 —— 它属于配置自检。

        Raises:
            InvalidParamError: 模型/厂商不存在或已停用、配置不完整。
            DataSourceUnavailableError: 上游调用失败（密钥、限流、网络等）。
        """
        model = VipModelRepository(session).get(model_key)
        if model is None:
            raise InvalidParamError("模型不存在：" + model_key[:64])
        provider = AiProviderRepository(session).get(model.provider_id)
        if provider is None:
            raise InvalidParamError("该模型未绑定厂商配置")
        if not provider.enabled:
            raise InvalidParamError("该厂商已停用，请先启用再测试")
        target = self.resolve(model, provider)
        if not target.ready():
            raise InvalidParamError("该厂商缺少 API Key 或 BaseURL，请先补全")
        try:
            reply = self.gateway.chat(target, list(messages))
        except AiUpstreamError as exc:
            raise DataSourceUnavailableError(f"调用失败：{exc}") from exc
        return ChatTestResponse(
            reply=reply.reply,
            model=reply.model or target.model_key,
            latencyMs=reply.latency_ms,
            reasoning=reply.reasoning,
        )

    def extra(self, row: AiProviderRow) -> Dict[str, object]:
        """预留的高级参数容器（当前未使用，保留扩展点）。"""
        try:
            data = json.loads(row.extra_json or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def pairs(self, session: Session) -> List[Tuple[VipModelRow, AiProviderRow]]:
        return VipModelRepository(session).usable()
