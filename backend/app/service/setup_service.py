"""首次运行初始化：创建第一个管理员账号。

为什么要有它:
    部署时自动生成随机管理员密码，用户根本不知道，只能去服务器翻 ``.env``；
    把"设账号密码"交回管理员本人，是最不容易出错的方式。

安全约束:
    ① 只在系统里**一个账号都没有**时可用，已有账号一律 403；
    ② 不做自动登录之外的任何权限动作，返回的令牌与正常登录同款；
    ③ 密码只存哈希，创建后不回显明文；强度校验在前端与服务端各做一次；
    ④ 接口只挂在管理端口（8849），public 端口根本不存在该路由。
"""

from __future__ import annotations

import re
from typing import Any, Dict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.models import UserRow, utcnow
from app.dto.setup import SetupRequest
from app.errors import ForbiddenError, InvalidParamError
from app.util.security import TOKEN_TTL_SECONDS, hash_password, make_token

#: 账号允许的字符：字母、数字、下划线、点、短横线（避免空格/中文导致输入法问题）
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
#: 弱密码黑名单（与部署文档里的示例一致，避免直接沿用）
_WEAK = {"admin123", "12345678", "password", "admin@123", "admin@123456"}


class SetupService:
    """初始化状态查询与首个管理员创建。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def status(self, session: Session) -> Dict[str, Any]:
        """返回系统是否已初始化。

        Args:
            session: 数据库会话。

        Returns:
            ``{"initialized": bool, "userCount": n, "defaultUsername": "admin"}``。
        """
        total = int(session.scalar(select(func.count()).select_from(UserRow)) or 0)
        return {
            "initialized": total > 0,
            "userCount": total,
            "defaultUsername": self.settings.admin_username or "admin",
        }

    def initialize(self, session: Session, req: SetupRequest) -> Dict[str, Any]:
        """创建第一个管理员，并直接返回登录令牌。

        Args:
            session: 数据库会话（由请求层提交）。
            req: 账号、密码、确认密码。

        Returns:
            ``{"token", "expiresIn", "user": {...}}``，与登录接口返回结构对齐。

        Raises:
            ForbiddenError: 系统已经有账号（已被初始化过）。
            InvalidParamError: 账号/密码不合规或两次密码不一致。
        """
        if int(session.scalar(select(func.count()).select_from(UserRow)) or 0) > 0:
            raise ForbiddenError("系统已完成初始化，请直接登录")

        username = req.username.strip()
        password = req.password
        if not _USERNAME_RE.match(username):
            raise InvalidParamError("账号需 3-32 位，只能包含字母、数字、下划线、点或短横线")
        if req.confirmPassword and req.confirmPassword != password:
            raise InvalidParamError("两次输入的密码不一致")
        self._check_password(username, password)

        row = UserRow(
            username=username,
            password_hash=hash_password(password),
            role="ADMIN",
            display_name=(req.displayName or "").strip() or "系统管理员",
            enabled=True,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(row)
        session.flush()

        token = make_token(
            {"sub": row.username, "uid": row.id, "role": row.role},
            self.settings.auth_secret_key,
        )
        return {
            "token": token,
            "expiresIn": TOKEN_TTL_SECONDS,
            "user": {
                "id": row.id,
                "username": row.username,
                "role": row.role,
                "displayName": row.display_name,
                "enabled": bool(row.enabled),
            },
        }

    @staticmethod
    def _check_password(username: str, password: str) -> None:
        """密码强度校验（服务端兜底，前端另有即时提示）。"""
        if len(password) < 8:
            raise InvalidParamError("密码至少 8 位")
        if len(password) > 128:
            raise InvalidParamError("密码最长 128 位")
        if password.lower() == username.lower():
            raise InvalidParamError("密码不能与账号相同")
        if password.lower() in _WEAK:
            raise InvalidParamError("该密码过于常见，请换一个")
        classes = sum(
            1 for ok in (
                any(c.islower() for c in password),
                any(c.isupper() for c in password),
                any(c.isdigit() for c in password),
                any(not c.isalnum() for c in password),
            ) if ok
        )
        if classes < 2:
            raise InvalidParamError("密码需包含大小写字母、数字、符号中的至少两类")
