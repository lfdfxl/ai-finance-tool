"""AI 分析分支：登录、用户/权限/功能开关业务逻辑。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.models import UserRow
from app.dto.access import (
    CurrentUser,
    FeatureFlagItem,
    LoginResponse,
    ModulePermissionItem,
    ModulePermissionResponse,
    UserItem,
)
from app.errors import ForbiddenError, InvalidParamError, UnauthorizedError
from app.repository.access_repo import AccessControlRepository, UserRepository
from app.repository.vip_repo import VipUserRepository
from app.util.security import (
    TOKEN_TTL_SECONDS,
    decode_token,
    hash_password,
    make_token,
    password_fingerprint,
    password_problem,
    verify_password,
)

#: 可授权的页面模块（key 与前端 data-view / data-fund-pane 对齐）
MODULES = (
    ("valuation-chart", "股价 / PE / PB 绘图"),
    ("market", "大盘数据"),
    ("finance", "财报数据"),
    ("dividend", "股息率 / 利差"),
    ("peer-compare", "同业对比"),
    ("fund-nav", "净值走势 / 历史位置"),
    ("dca", "模拟定投"),
    ("fund-compare", "基金对比"),
)
#: 数据接口 -> 功能开关，关闭后对应接口直接 403
FEATURE_BY_PATH = (
    ("/market", "market"),
    ("/finance", "finance"),
    ("/dividend-yield", "dividend"),
    ("/peer-compare", "peer_compare"),
    ("/dca-backtest", "dca"),
    ("/funds/compare", "fund_compare"),
)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _user_item(row: UserRow) -> UserItem:
    return UserItem(
        id=row.id, username=row.username, role=row.role,
        displayName=row.display_name, enabled=bool(row.enabled),
        createdAt=row.created_at.isoformat(timespec="seconds") if row.created_at else "",
    )


class AccessService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    # ------------------------------------------------------------------ 初始化
    def ensure_bootstrap_admin(self, session: Session) -> None:
        """启动时幂等创建初始管理员，密码来自 .env，不写死在迁移 SQL 里。"""
        repo = UserRepository(session)
        if repo.get_by_username(self.settings.admin_username) is not None:
            return
        repo.add(UserRow(
            username=self.settings.admin_username,
            password_hash=hash_password(self.settings.admin_initial_password),
            role="ADMIN",
            display_name="系统管理员",
            enabled=True,
            created_at=_now(),
            updated_at=_now(),
        ))
        session.commit()

    # -------------------------------------------------------------------- 登录
    def login(self, session: Session, username: str, password: str) -> LoginResponse:
        row = UserRepository(session).get_by_username(username)
        if row is None or not row.enabled or not verify_password(password, row.password_hash):
            raise UnauthorizedError("账号或密码错误")
        claims = {
            "sub": row.username, "uid": row.id, "role": row.role,
            # 口令指纹进令牌：改密后旧令牌立即失效，不用等 8 小时自然过期
            "pv": password_fingerprint(row.password_hash),
        }
        token = make_token(claims, self.settings.auth_secret_key)
        return LoginResponse(
            token=token, expiresIn=TOKEN_TTL_SECONDS,
            id=row.id, username=row.username, role=row.role,
            displayName=row.display_name, enabled=bool(row.enabled),
        )

    def current(self, session: Session, token: Optional[str]) -> Optional[UserRow]:
        if not token:
            return None
        claims = decode_token(token, self.settings.auth_secret_key)
        if claims is None:
            return None
        # VIP 令牌与管理员令牌的 uid 各自在自己的表里自增，数字会重复。
        # 必须靠 typ 先把两条链路分开，否则 VIP 的 uid=1 会被当成 users 表里的 1 号账号。
        if claims.get("typ") == "vip":
            return None
        row = UserRepository(session).get(int(claims.get("uid", 0)))
        if row is None or not row.enabled or row.role != claims.get("role"):
            return None
        if claims.get("pv") != password_fingerprint(row.password_hash):
            # 改过密码（或旧版本签发的无指纹令牌）→ 一律失效
            return None
        return row

    def require_admin(self, session: Session, token: Optional[str]) -> UserRow:
        row = self.current(session, token)
        if row is None:
            raise UnauthorizedError()
        if row.role != "ADMIN":
            raise ForbiddenError("仅管理员可以操作")
        return row

    @staticmethod
    def to_current(row: UserRow) -> CurrentUser:
        return CurrentUser(
            id=row.id, username=row.username, role=row.role,
            displayName=row.display_name, enabled=bool(row.enabled),
        )

    # ---------------------------------------------------------------- 用户管理
    def list_users(self, session: Session) -> List[UserItem]:
        return [_user_item(r) for r in UserRepository(session).list()]

    def create_user(
        self, session: Session, username: str, password: str,
        role: str, display_name: str,
    ) -> UserItem:
        repo = UserRepository(session)
        if repo.get_by_username(username) is not None:
            raise InvalidParamError("账号已存在")
        if VipUserRepository(session).get_by_username(username) is not None:
            # VIP 与管理员分表存放，同名会让"登录先查哪张表"变得含糊，禁止重名
            raise InvalidParamError("该账号名已被 VIP 用户占用，请换一个")
        if role not in ("ADMIN", "USER"):
            raise InvalidParamError("角色只能是 ADMIN 或 USER")
        problem = password_problem(password, username)
        if problem:
            raise InvalidParamError(problem)
        row = repo.add(UserRow(
            username=username, password_hash=hash_password(password),
            role=role, display_name=display_name, enabled=True,
            created_at=_now(), updated_at=_now(),
        ))
        session.commit()
        return _user_item(row)

    def update_user(
        self, session: Session, user_id: int, *, display_name: Optional[str] = None,
        role: Optional[str] = None, enabled: Optional[bool] = None,
        password: Optional[str] = None, operator_id: int,
    ) -> UserItem:
        repo = UserRepository(session)
        row = repo.get(user_id)
        if row is None:
            raise InvalidParamError("账号不存在")
        if user_id == operator_id and (enabled is False or (role and role != "ADMIN")):
            raise InvalidParamError("不能停用或降级当前登录的管理员")
        if row.role == "ADMIN" and enabled is False:
            admins = [u for u in repo.list() if u.role == "ADMIN" and u.enabled]
            if len(admins) <= 1:
                raise InvalidParamError("至少保留一名启用的管理员")
        if display_name is not None:
            row.display_name = display_name
        if role is not None:
            if role not in ("ADMIN", "USER"):
                raise InvalidParamError("角色只能是 ADMIN 或 USER")
            row.role = role
        if enabled is not None:
            row.enabled = enabled
        if password is not None:
            problem = password_problem(password, row.username)
            if problem:
                raise InvalidParamError(problem)
            row.password_hash = hash_password(password)
        row.updated_at = _now()
        session.commit()
        return _user_item(row)

    def delete_user(self, session: Session, user_id: int, operator_id: int) -> None:
        repo = UserRepository(session)
        row = repo.get(user_id)
        if row is None:
            raise InvalidParamError("账号不存在")
        if user_id == operator_id:
            raise InvalidParamError("不能删除当前登录的账号")
        if row.role == "ADMIN":
            admins = [u for u in repo.list() if u.role == "ADMIN"]
            if len(admins) <= 1:
                raise InvalidParamError("至少保留一名管理员")
        repo.delete(row)
        session.commit()

    # ------------------------------------------------------------ 模块权限 / 开关
    def module_permissions(self, session: Session, role: str) -> ModulePermissionResponse:
        saved = AccessControlRepository(session).permissions(role)
        items = [
            ModulePermissionItem(moduleKey=key, name=label, allowed=saved.get(key, True))
            for key, label in MODULES
        ]
        return ModulePermissionResponse(role=role, items=items)  # type: ignore[arg-type]

    def set_module_permissions(
        self, session: Session, role: str, items: List[ModulePermissionItem]
    ) -> ModulePermissionResponse:
        if role not in ("ADMIN", "USER"):
            raise InvalidParamError("角色只能是 ADMIN 或 USER")
        repo = AccessControlRepository(session)
        for item in items:
            if item.moduleKey not in dict(MODULES):
                raise InvalidParamError("未知模块：" + item.moduleKey)
            repo.set_permission(role, item.moduleKey, item.allowed)
        session.commit()
        return self.module_permissions(session, role)

    def features(self, session: Session) -> List[FeatureFlagItem]:
        return [
            FeatureFlagItem(featureKey=r.feature_key, name=r.name, enabled=bool(r.enabled))
            for r in AccessControlRepository(session).features()
        ]

    def set_feature(self, session: Session, key: str, enabled: bool) -> List[FeatureFlagItem]:
        if AccessControlRepository(session).set_feature(key, enabled) is None:
            raise InvalidParamError("未知功能：" + key)
        session.commit()
        return self.features(session)

    def effective_config(self, session: Session, token: Optional[str]) -> Dict[str, object]:
        """给前端的当前生效配置：普通用户匿名即 USER，管理员按令牌识别。"""
        user = self.current(session, token)
        role = user.role if user else "USER"
        perms = self.module_permissions(session, role)
        return {
            "authenticated": user is not None,
            "user": self.to_current(user).model_dump() if user else None,
            "role": role,
            "modules": [i.model_dump() for i in perms.items],
            "features": [f.model_dump() for f in self.features(session)],
        }

    def check_access(self, session: Session, role: str, module_key: str) -> None:
        """普通用户的模块访问校验；管理员始终允许（功能开关单独判断）。"""
        if role == "ADMIN":
            return
        allowed = AccessControlRepository(session).permissions("USER").get(module_key, True)
        if not allowed:
            raise ForbiddenError("该模块已被管理员关闭")

    def check_feature(self, session: Session, feature_key: str) -> None:
        enabled = AccessControlRepository(session).feature_map().get(feature_key, True)
        if not enabled:
            raise ForbiddenError("该功能已被管理员停用")
