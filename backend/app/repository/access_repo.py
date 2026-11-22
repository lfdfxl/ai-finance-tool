"""账号、角色模块权限与功能开关仓储。"""

from __future__ import annotations

from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import FeatureFlagRow, RoleModulePermissionRow, UserRow


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: int) -> Optional[UserRow]:
        return self.session.get(UserRow, user_id)

    def get_by_username(self, username: str) -> Optional[UserRow]:
        return self.session.execute(
            select(UserRow).where(UserRow.username == username)
        ).scalar_one_or_none()

    def list(self) -> List[UserRow]:
        return list(self.session.execute(select(UserRow).order_by(UserRow.id)).scalars().all())

    def add(self, row: UserRow) -> UserRow:
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, row: UserRow) -> None:
        self.session.delete(row)
        self.session.flush()


class AccessControlRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def permissions(self, role: str) -> Dict[str, bool]:
        rows = self.session.execute(
            select(RoleModulePermissionRow).where(RoleModulePermissionRow.role == role)
        ).scalars().all()
        return {r.module_key: bool(r.allowed) for r in rows}

    def set_permission(self, role: str, module_key: str, allowed: bool) -> None:
        row = self.session.get(RoleModulePermissionRow, (role, module_key))
        if row is None:
            self.session.add(
                RoleModulePermissionRow(role=role, module_key=module_key, allowed=allowed)
            )
        else:
            row.allowed = allowed
        self.session.flush()

    def features(self) -> List[FeatureFlagRow]:
        return list(self.session.execute(select(FeatureFlagRow).order_by(FeatureFlagRow.feature_key)).scalars().all())

    def feature_map(self) -> Dict[str, bool]:
        return {r.feature_key: bool(r.enabled) for r in self.features()}

    def set_feature(self, feature_key: str, enabled: bool) -> Optional[FeatureFlagRow]:
        row = self.session.get(FeatureFlagRow, feature_key)
        if row is None:
            return None
        row.enabled = enabled
        self.session.flush()
        return row
