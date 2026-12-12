"""VIP 用户组与 AI 调用配额业务逻辑（AI 分析分支）。

三条硬约束（对应用户需求）:
    1. **账号隔离**：VIP 只在 ``vip_users`` 表，令牌带 ``typ=vip``；管理员
       链路遇到 ``typ=vip`` 一律视为未登录，VIP 链路遇到非 vip 令牌一律拒绝。
       两条链路查的是不同的表，不存在同一张表里混存两类账号的情况。
    2. **配额可管可限**：累计次数 + 每日次数双维度，扣减用条件 UPDATE 原子完成；
       上游失败自动回退，不让用户为失败调用买单。
    3. **模型范围可控**：模型 key 必须先存在于 ``vip_models`` 白名单，且在该
       用户的授权集合内，否则直接 403；请求里传任意字符串都无法越过这一层。
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Sequence

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.models import VipAiCallRow, VipModelRow, VipUserRow
from app.dto.vip import (
    VipCallRecord,
    VipChatResponse,
    VipLoginResponse,
    VipModelItem,
    VipUsage,
    VipUserItem,
)
from app.errors import (
    DataSourceUnavailableError,
    ForbiddenError,
    InvalidParamError,
    UnauthorizedError,
)
from app.repository.access_repo import AccessControlRepository, UserRepository
from app.repository.vip_repo import (
    AiProviderRepository,
    VipCallRepository,
    VipModelRepository,
    VipUserRepository,
)
from app.service.ai_gateway import AiGateway, AiUpstreamError
from app.util.security import (
    TOKEN_TTL_SECONDS, decode_token, hash_password, make_token, password_fingerprint,
    password_problem, verify_password,
)

logger = logging.getLogger(__name__)

#: AI 应用的功能开关 key（关闭后 VIP 也无法调用）
AI_FEATURE_KEY = "ai_app"
#: 令牌角色标记：用于把 VIP 令牌与管理员令牌彻底分开
VIP_TOKEN_TYPE = "vip"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: Optional[datetime]) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def _today_start_utc() -> datetime:
    """本地自然日 0 点对应的 UTC 时间（naive，与库内时间口径一致）。

    每日额度按使用者所在的本地日历日重置，而不是 UTC 日：国内用户在东八区，
    若按 UTC 会把「今天」切在早上 8 点，与用户直觉不符。
    """
    local = datetime.now().astimezone()
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(timezone.utc).replace(tzinfo=None)


class VipService:
    """VIP 账号、配额、模型范围与 AI 调用。"""

    def __init__(
        self, settings: Settings, gateway: AiGateway, providers: "AiProviderService"
    ) -> None:
        self.settings = settings
        self.gateway = gateway
        self.providers = providers

    # ------------------------------------------------------------------ 内部
    @staticmethod
    def _remaining(total: int, used: int) -> int:
        return -1 if total < 0 else max(0, total - used)

    def _item(
        self, row: VipUserRow, today_used: int, models: Sequence[str], last_call: Optional[datetime]
    ) -> VipUserItem:
        return VipUserItem(
            id=row.id,
            username=row.username,
            displayName=row.display_name,
            enabled=bool(row.enabled),
            quotaTotal=row.quota_total,
            quotaDaily=row.quota_daily,
            quotaUsed=row.quota_used,
            remaining=self._remaining(row.quota_total, row.quota_used),
            todayUsed=today_used,
            models=list(models),
            note=row.note,
            lastCallAt=_iso(last_call),
            createdAt=_iso(row.created_at),
        )

    def _models_of(self, session: Session, vip_user_id: int) -> List[str]:
        return [m.model_key for m, _p in VipModelRepository(session).allowed_for(vip_user_id)]

    # ------------------------------------------------------------------ 登录
    def login(self, session: Session, username: str, password: str) -> VipLoginResponse:
        """VIP 登录。只查 vip_users 表，用户名/密码错误一律同一条提示。"""
        row = VipUserRepository(session).get_by_username(username)
        if row is None or not bool(row.enabled) or not verify_password(password, row.password_hash):
            raise UnauthorizedError("账号或密码错误，或该账号已被停用")
        token = make_token(
            {
                "sub": row.username, "uid": row.id, "role": "VIP", "typ": VIP_TOKEN_TYPE,
                "pv": password_fingerprint(row.password_hash),
            },
            self.settings.auth_secret_key,
        )
        return VipLoginResponse(
            token=token,
            expiresIn=TOKEN_TTL_SECONDS,
            id=row.id,
            username=row.username,
            displayName=row.display_name,
        )

    def current(self, session: Session, token: Optional[str]) -> Optional[VipUserRow]:
        """解析 VIP 令牌；非 VIP 令牌（含管理员令牌）一律返回 None。"""
        if not token:
            return None
        claims = decode_token(token, self.settings.auth_secret_key)
        if claims is None or claims.get("typ") != VIP_TOKEN_TYPE:
            return None
        row = VipUserRepository(session).get(int(claims.get("uid", 0)))
        if row is None or not bool(row.enabled) or row.username != claims.get("sub"):
            return None
        if claims.get("pv") != password_fingerprint(row.password_hash):
            return None
        return row

    def require_vip(self, session: Session, token: Optional[str]) -> VipUserRow:
        row = self.current(session, token)
        if row is None:
            raise UnauthorizedError("请先登录 VIP 账号")
        return row

    # ------------------------------------------------------------------ 管理
    def list_users(self, session: Session) -> List[VipUserItem]:
        users = VipUserRepository(session).list()
        calls = VipCallRepository(session)
        try:
            today_map = calls.daily_counts(_today_start_utc())
        except Exception:  # noqa: BLE001 - 统计失败不应让用户列表整体报错
            logger.warning("VIP 今日调用统计失败，按 0 处理")
            today_map = {}
        return [
            self._item(
                row,
                today_map.get(row.id, 0),
                self._models_of(session, row.id),
                calls.last_call_at(row.id),
            )
            for row in users
        ]

    def create_user(
        self,
        session: Session,
        username: str,
        password: str,
        display_name: str,
        quota_total: int,
        quota_daily: int,
        note: str,
        models: Sequence[str],
    ) -> VipUserItem:
        username = username.strip()
        if VipUserRepository(session).get_by_username(username) is not None:
            raise InvalidParamError("VIP 账号已存在")
        # 跨表重名会让「登录时先查哪张表」变得含糊，直接从源头禁止
        if UserRepository(session).get_by_username(username) is not None:
            raise InvalidParamError("该账号名已被管理员/普通用户占用，请换一个")
        keys = self._validate_models(session, models)
        problem = password_problem(password, username)
        if problem:
            raise InvalidParamError(problem)
        row = VipUserRepository(session).add(VipUserRow(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name,
            enabled=True,
            quota_total=quota_total if quota_total != 0 else self.settings.vip_default_quota_total,
            quota_daily=quota_daily if quota_daily != 0 else self.settings.vip_default_quota_daily,
            quota_used=0,
            note=note,
            created_at=_now(),
            updated_at=_now(),
        ))
        if keys:
            VipModelRepository(session).set_grants(row.id, keys)
        session.commit()
        return self._item(row, 0, self._models_of(session, row.id), None)

    def update_user(
        self,
        session: Session,
        vip_user_id: int,
        *,
        display_name: Optional[str] = None,
        password: Optional[str] = None,
        enabled: Optional[bool] = None,
        quota_total: Optional[int] = None,
        quota_daily: Optional[int] = None,
        note: Optional[str] = None,
    ) -> VipUserItem:
        row = VipUserRepository(session).get(vip_user_id)
        if row is None:
            raise InvalidParamError("VIP 账号不存在")
        if display_name is not None:
            row.display_name = display_name
        if password is not None:
            problem = password_problem(password, row.username)
            if problem:
                raise InvalidParamError(problem)
            row.password_hash = hash_password(password)
        if enabled is not None:
            row.enabled = enabled
        if quota_total is not None:
            row.quota_total = quota_total
        if quota_daily is not None:
            row.quota_daily = quota_daily
        if note is not None:
            row.note = note
        row.updated_at = _now()
        session.commit()
        today = VipCallRepository(session).count_ok_since(row.id, _today_start_utc())
        return self._item(
            row, today, self._models_of(session, row.id),
            VipCallRepository(session).last_call_at(row.id),
        )

    def delete_user(self, session: Session, vip_user_id: int) -> None:
        repo = VipUserRepository(session)
        row = repo.get(vip_user_id)
        if row is None:
            raise InvalidParamError("VIP 账号不存在")
        VipModelRepository(session).set_grants(vip_user_id, [])
        repo.delete(row)
        session.commit()

    def set_quota(
        self, session: Session, vip_user_id: int, quota_total: int, quota_daily: int, reset_used: bool
    ) -> VipUserItem:
        row = VipUserRepository(session).get(vip_user_id)
        if row is None:
            raise InvalidParamError("VIP 账号不存在")
        row.quota_total = quota_total
        row.quota_daily = quota_daily
        if reset_used:
            row.quota_used = 0
        row.updated_at = _now()
        session.commit()
        today = VipCallRepository(session).count_ok_since(row.id, _today_start_utc())
        return self._item(
            row, today, self._models_of(session, row.id),
            VipCallRepository(session).last_call_at(row.id),
        )

    def set_models(self, session: Session, vip_user_id: int, models: Sequence[str]) -> VipUserItem:
        if VipUserRepository(session).get(vip_user_id) is None:
            raise InvalidParamError("VIP 账号不存在")
        keys = self._validate_models(session, models)
        VipModelRepository(session).set_grants(vip_user_id, keys)
        session.commit()
        row = VipUserRepository(session).get(vip_user_id)
        assert row is not None
        today = VipCallRepository(session).count_ok_since(row.id, _today_start_utc())
        return self._item(
            row, today, self._models_of(session, row.id),
            VipCallRepository(session).last_call_at(row.id),
        )

    def _validate_models(self, session: Session, models: Sequence[str]) -> List[str]:
        """校验模型 key 全部在白名单内，去重保序。"""
        known = {m.model_key for m in VipModelRepository(session).models()}
        out: List[str] = []
        for key in models:
            if key not in known:
                raise InvalidParamError("未知模型：" + str(key)[:64])
            if key not in out:
                out.append(key)
        return out

    def catalog(self, session: Session, vip_user_id: Optional[int] = None) -> List[VipModelItem]:
        """模型目录；给定 VIP 时附带「是否已授权给他」。

        只列"能真正调起来"的模型（厂商本身必须启用），否则管理员会在授权列表里
        看到一堆点了就报错的条目。
        """
        providers = {p.id: p.name for p in AiProviderRepository(session).list()}
        usable = VipModelRepository(session).usable()
        if vip_user_id is None:
            return [
                VipModelItem(modelKey=m.model_key, name=m.name, enabled=bool(m.enabled),
                             granted=bool(m.enabled),
                             contextWindow=m.context_window,
                             providerName=providers.get(m.provider_id, ""))
                for m, _p in usable
            ]
        allowed = {m.model_key for m, _p in VipModelRepository(session).allowed_for(vip_user_id)}
        return [
            VipModelItem(modelKey=m.model_key, name=m.name, enabled=bool(m.enabled),
                         granted=(m.model_key in allowed),
                         contextWindow=m.context_window,
                         providerName=providers.get(m.provider_id, ""))
            for m, _p in usable
        ]

    def set_model_enabled(self, session: Session, model_key: str, enabled: bool) -> List[VipModelItem]:
        model: Optional[VipModelRow] = VipModelRepository(session).get(model_key)
        if model is None:
            raise InvalidParamError("未知模型：" + model_key[:64])
        model.enabled = enabled
        model.updated_at = _now()
        session.commit()
        return self.catalog(session)

    # ------------------------------------------------------------------ 用量
    def usage(self, session: Session, vip_user_id: int, recent_limit: int = 10) -> VipUsage:
        row = VipUserRepository(session).get(vip_user_id)
        if row is None:
            raise InvalidParamError("VIP 账号不存在")
        calls = VipCallRepository(session)
        today_used = calls.count_ok_since(vip_user_id, _today_start_utc())
        recent = [
            VipCallRecord(
                at=_iso(c.created_at), model=c.model_key, status=c.status,
                latencyMs=c.latency_ms, promptChars=c.prompt_chars,
                replyChars=c.reply_chars, error=c.error,
            )
            for c in calls.recent(vip_user_id, recent_limit)
        ]
        return VipUsage(
            quotaTotal=row.quota_total,
            quotaDaily=row.quota_daily,
            quotaUsed=row.quota_used,
            remaining=self._remaining(row.quota_total, row.quota_used),
            todayUsed=today_used,
            todayRemaining=self._remaining(row.quota_daily, today_used),
            models=[
                VipModelItem(modelKey=m.model_key, name=m.name, enabled=True, granted=True,
                             contextWindow=m.context_window, providerName=p.name)
                for m, p in VipModelRepository(session).allowed_for(vip_user_id)
            ],
            recentCalls=recent,
        )

    # -------------------------------------------------------------------- AI
    def _guard(
        self, session: Session, user: VipUserRow, model: Optional[str]
    ) -> tuple:
        """调用前的四道校验（开关 / 模型范围 / 每日额度 / 目标完整性）。

        非流式与流式共用，避免两条链路的口径慢慢跑偏。
        """
        enabled = AccessControlRepository(session).feature_map().get(AI_FEATURE_KEY, True)
        if not enabled:
            raise ForbiddenError("AI 应用已被管理员停用")

        allowed = VipModelRepository(session).allowed_for(user.id)
        if not allowed:
            raise ForbiddenError("管理员尚未为你的账号分配可用模型")
        chosen: Optional[tuple] = None
        if model:
            chosen = next(((m, p) for m, p in allowed if m.model_key == model), None)
            if chosen is None:
                raise ForbiddenError("该模型不在你的授权范围内")
        else:
            chosen = next(((m, p) for m, p in allowed if m.is_default), allowed[0])
        model_row, provider_row = chosen

        today_used = VipCallRepository(session).count_ok_since(user.id, _today_start_utc())
        if user.quota_daily >= 0 and today_used >= user.quota_daily:
            raise ForbiddenError(f"今日调用次数已用完（每日上限 {user.quota_daily} 次），请明天再试")

        target = self.providers.resolve(model_row, provider_row)
        if not target.ready():
            raise InvalidParamError("AI 模型服务尚未配置完整，请联系管理员在管理后台完善厂商配置")
        return model_row, target

    def _reserve(self, session: Session, user: VipUserRow) -> None:
        """累计额度：条件 UPDATE 原子预扣，超额则拒绝。"""
        quota_total = user.quota_total
        if not VipUserRepository(session).reserve_quota(user.id):
            session.rollback()
            raise ForbiddenError(
                f"累计调用次数已用完（上限 {quota_total} 次），请联系管理员续次"
            )
        session.commit()

    def chat(
        self, session: Session, user: VipUserRow, model: Optional[str], messages: List[Dict[str, str]]
    ) -> VipChatResponse:
        """VIP 调用 AI（非流式）：校验 → 预扣 → 上游 → 记账。"""
        model_row, target = self._guard(session, user, model)
        self._reserve(session, user)
        calls = VipCallRepository(session)

        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        try:
            reply = self.gateway.chat(target, messages)
        except AiUpstreamError as exc:
            # 上游失败：回退额度，并留一条失败流水（便于管理员判断是配额问题还是服务问题）
            VipUserRepository(session).refund_quota(user.id)
            calls.add(VipAiCallRow(
                vip_user_id=user.id, model_key=model_row.model_key, status="ERROR",
                prompt_chars=prompt_chars, reply_chars=0, latency_ms=0,
                error=str(exc)[:200], created_at=_now(),
            ))
            session.commit()
            raise DataSourceUnavailableError(str(exc)) from exc

        calls.add(VipAiCallRow(
            vip_user_id=user.id, model_key=model_row.model_key, status="OK",
            prompt_chars=prompt_chars, reply_chars=len(reply.reply),
            latency_ms=reply.latency_ms, error="", created_at=_now(),
        ))
        session.commit()

        session.refresh(user)
        today_used = calls.count_ok_since(user.id, _today_start_utc())
        return VipChatResponse(
            reply=reply.reply,
            model=reply.model or model_row.upstream_model or model_row.model_key,
            configured=True,
            remaining=self._remaining(user.quota_total, user.quota_used),
            todayUsed=today_used,
            latencyMs=reply.latency_ms,
        )

    def chat_stream(
        self, session: Session, user: VipUserRow, model: Optional[str], messages: List[Dict[str, str]]
    ) -> Iterator[Dict[str, object]]:
        """VIP 流式调用 AI：逐事件产出 ``start / reasoning / content / done / error``。

        为什么要流式（用户明确要求）:
            推理模型会先思考几十秒再吐正文，非流式在这段时间里毫无反馈，
            用户会以为应用卡死。流式把 ``reasoning_content`` 与正文分别推给前端，
            前端可实时显示"思考过程"和生成中的文字。

        记账口径（与记录一次成功调用等价）:
            - 正常结束：记一条 OK，扣 1 次；
            - 上游报错：回退额度并记 ERROR；
            - 客户端中途断开：已产生输出就按 OK 计（上游已经计过费），
              一个字都没产出才回退。
        """
        model_row, target = self._guard(session, user, model)
        self._reserve(session, user)
        calls = VipCallRepository(session)
        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        started = time.perf_counter()
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        recorded = {"done": False}

        def _record(status: str, error: str, latency_ms: int) -> None:
            if recorded["done"]:
                return
            recorded["done"] = True
            calls.add(VipAiCallRow(
                vip_user_id=user.id, model_key=model_row.model_key, status=status,
                prompt_chars=prompt_chars,
                reply_chars=len("".join(content_parts)),
                latency_ms=latency_ms, error=error[:200], created_at=_now(),
            ))
            session.commit()

        yield {"type": "start", "model": target.model_key}
        try:
            for event in self.gateway.chat_stream(target, messages):
                if event.get("type") == "reasoning":
                    reasoning_parts.append(str(event.get("text", "")))
                else:
                    content_parts.append(str(event.get("text", "")))
                yield event
        except AiUpstreamError as exc:
            VipUserRepository(session).refund_quota(user.id)
            _record("ERROR", str(exc), 0)
            yield {"type": "error", "message": str(exc)}
            return
        except GeneratorExit:
            # 客户端关闭连接：有输出按成功计，无输出回退额度
            if content_parts or reasoning_parts:
                _record("OK", "", int((time.perf_counter() - started) * 1000))
            else:
                VipUserRepository(session).refund_quota(user.id)
                _record("ERROR", "客户端中断", 0)
            raise

        latency_ms = int((time.perf_counter() - started) * 1000)
        _record("OK", "", latency_ms)
        session.refresh(user)
        today_used = calls.count_ok_since(user.id, _today_start_utc())
        yield {
            "type": "done",
            "model": target.model_key,
            "latencyMs": latency_ms,
            "remaining": self._remaining(user.quota_total, user.quota_used),
            "todayUsed": today_used,
            "reply": "".join(content_parts),
            "reasoning": "".join(reasoning_parts)[:8000],
        }

    # ------------------------------------------------------- VIP 自助视图数据
    def self_view(self, session: Session, user: VipUserRow) -> Dict[str, object]:
        """VIP 登录后看到的身份与额度（前端据此渲染，不含任何管理字段）。

        ``configured`` 表示"服务端是否已有可调用的模型"：为 False 时前端提示
        联系管理员并禁用发送，同时后端也不会扣减任何次数。
        """
        usage = self.usage(session, user.id, recent_limit=5)
        return {
            "id": user.id,
            "username": user.username,
            "displayName": user.display_name,
            "role": "VIP",
            "usage": usage.model_dump(),
            "configured": self.providers.has_usable(session),
        }
