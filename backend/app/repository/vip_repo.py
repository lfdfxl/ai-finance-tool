"""VIP 账号、模型授权与调用流水仓储（AI 分析分支）。

安全约定:
    - 全部查询走 SQLAlchemy 参数化绑定，本文件不拼接任何用户输入字符串；
    - VIP 数据只出现在 vip_* 表，与 users / role_module_permissions 无任何 join，
      因此即使某处逻辑被绕过，也无法从 VIP 链路读到管理员数据（反之亦然）。
    - 模型 key 必须先在 vip_models 白名单里存在，才可能被写入授权表。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.domain.models import (
    AiProviderRow,
    VipAiCallRow,
    VipModelRow,
    VipUserModelRow,
    VipUserRow,
)


class VipUserRepository:
    """VIP 账号仓储（只操作 vip_users 表）。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, vip_user_id: int) -> Optional[VipUserRow]:
        return self.session.get(VipUserRow, vip_user_id)

    def get_by_username(self, username: str) -> Optional[VipUserRow]:
        return self.session.execute(
            select(VipUserRow).where(VipUserRow.username == username)
        ).scalar_one_or_none()

    def list(self) -> List[VipUserRow]:
        return list(
            self.session.execute(select(VipUserRow).order_by(VipUserRow.id)).scalars().all()
        )

    def add(self, row: VipUserRow) -> VipUserRow:
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, row: VipUserRow) -> None:
        self.session.delete(row)
        self.session.flush()

    def reserve_quota(self, vip_user_id: int) -> bool:
        """原子预扣一次调用额度，返回是否扣减成功。

        用 ``UPDATE ... WHERE quota_used < quota_total`` 的条件更新，让
        「判断是否超额」与「加一」发生在同一条语句里：并发请求不会因为
        「先查后改」而同时通过校验，导致超配额。
        """
        result = self.session.execute(
            update(VipUserRow)
            .where(
                VipUserRow.id == vip_user_id,
                VipUserRow.enabled.is_(True),
                or_(VipUserRow.quota_total < 0, VipUserRow.quota_used < VipUserRow.quota_total),
            )
            .values(quota_used=VipUserRow.quota_used + 1)
        )
        self.session.flush()
        return bool(result.rowcount)

    def refund_quota(self, vip_user_id: int) -> None:
        """回退一次额度（上游调用失败时用，避免用户为失败白扣次数）。"""
        self.session.execute(
            update(VipUserRow)
            .where(VipUserRow.id == vip_user_id, VipUserRow.quota_used > 0)
            .values(quota_used=VipUserRow.quota_used - 1)
        )
        self.session.flush()


class AiProviderRepository:
    """大模型厂商配置仓储（只操作 ai_providers 表）。

    密钥列存的是密文，本层不做任何加解密 —— 加解密属于服务层，避免"随手
    打印一行 row 就把密钥带进日志"。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, provider_id: int) -> Optional[AiProviderRow]:
        return self.session.get(AiProviderRow, provider_id)

    def list(self) -> List[AiProviderRow]:
        return list(
            self.session.execute(select(AiProviderRow).order_by(AiProviderRow.id)).scalars().all()
        )

    def add(self, row: AiProviderRow) -> AiProviderRow:
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, row: AiProviderRow) -> None:
        self.session.delete(row)
        self.session.flush()


class VipModelRepository:
    """模型白名单与用户授权范围。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def models(self) -> List[VipModelRow]:
        return list(
            self.session.execute(
                select(VipModelRow).order_by(VipModelRow.sort_order, VipModelRow.model_key)
            ).scalars().all()
        )

    def by_provider(self, provider_id: int) -> List[VipModelRow]:
        return list(self.session.execute(
            select(VipModelRow)
            .where(VipModelRow.provider_id == provider_id)
            .order_by(VipModelRow.sort_order, VipModelRow.model_key)
        ).scalars().all())

    def enabled_keys(self) -> List[str]:
        return [m.model_key for m in self.models() if m.enabled]

    def get(self, model_key: str) -> Optional[VipModelRow]:
        return self.session.get(VipModelRow, model_key)

    def add(self, row: VipModelRow) -> VipModelRow:
        self.session.add(row)
        self.session.flush()
        return row

    def delete(self, row: VipModelRow) -> None:
        self.session.delete(row)
        self.session.flush()

    def usable(self) -> List[Tuple[VipModelRow, AiProviderRow]]:
        """可真正调用的模型：自身启用 + 所属厂商存在且启用。"""
        rows = self.session.execute(
            select(VipModelRow, AiProviderRow)
            .join(AiProviderRow, AiProviderRow.id == VipModelRow.provider_id)
            .where(VipModelRow.enabled.is_(True), AiProviderRow.enabled.is_(True))
            .order_by(VipModelRow.sort_order, VipModelRow.model_key)
        ).all()
        return [(m, p) for m, p in rows]

    def granted(self, vip_user_id: int) -> Dict[str, bool]:
        """返回该用户显式授权的模型集合（空字典表示未单独配置）。"""
        rows = self.session.execute(
            select(VipUserModelRow).where(VipUserModelRow.vip_user_id == vip_user_id)
        ).scalars().all()
        return {r.model_key: True for r in rows}

    def set_grants(self, vip_user_id: int, model_keys: Sequence[str]) -> None:
        """整体替换授权范围（先删后插，同一事务内完成）。"""
        self.session.execute(
            delete(VipUserModelRow).where(VipUserModelRow.vip_user_id == vip_user_id)
        )
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for key in model_keys:
            self.session.add(
                VipUserModelRow(vip_user_id=vip_user_id, model_key=key, granted_at=now)
            )
        self.session.flush()

    def revoke_model(self, model_key: str) -> None:
        """删除指向某模型的全部授权（模型下架/厂商删除时保持一致）。"""
        self.session.execute(
            delete(VipUserModelRow).where(VipUserModelRow.model_key == model_key)
        )
        self.session.flush()

    def allowed_for(self, vip_user_id: int) -> List[Tuple[VipModelRow, AiProviderRow]]:
        """该用户实际可用的模型：显式授权优先，未配置则用全部可用模型。

        返回 (模型, 厂商) 二元组 —— 调用时必须拿到厂商配置，否则只有模型名
        没有任何意义（同一个名字在不同厂商是不同的服务）。
        """
        usable = self.usable()
        granted = self.granted(vip_user_id)
        if not granted:
            return usable
        return [(m, p) for m, p in usable if m.model_key in granted]


class VipCallRepository:
    """AI 调用流水（实时统计）。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, row: VipAiCallRow) -> VipAiCallRow:
        self.session.add(row)
        self.session.flush()
        return row

    def count_ok_since(self, vip_user_id: int, since: datetime) -> int:
        return int(self.session.execute(
            select(func.count(VipAiCallRow.id)).where(
                VipAiCallRow.vip_user_id == vip_user_id,
                VipAiCallRow.status == "OK",
                VipAiCallRow.created_at >= since,
            )
        ).scalar_one())

    def count_ok(self, vip_user_id: int) -> int:
        return int(self.session.execute(
            select(func.count(VipAiCallRow.id)).where(
                VipAiCallRow.vip_user_id == vip_user_id,
                VipAiCallRow.status == "OK",
            )
        ).scalar_one())

    def last_call_at(self, vip_user_id: int) -> Optional[datetime]:
        return self.session.execute(
            select(func.max(VipAiCallRow.created_at)).where(
                VipAiCallRow.vip_user_id == vip_user_id
            )
        ).scalar_one_or_none()

    def recent(self, vip_user_id: int, limit: int = 10) -> List[VipAiCallRow]:
        return list(self.session.execute(
            select(VipAiCallRow)
            .where(VipAiCallRow.vip_user_id == vip_user_id)
            .order_by(VipAiCallRow.id.desc())
            .limit(limit)
        ).scalars().all())

    def daily_counts(self, since: datetime) -> Dict[int, int]:
        """按用户统计 since 之后成功调用次数，一次查询给全部 VIP 出数。"""
        rows = self.session.execute(
            select(VipAiCallRow.vip_user_id, func.count(VipAiCallRow.id))
            .where(VipAiCallRow.status == "OK", VipAiCallRow.created_at >= since)
            .group_by(VipAiCallRow.vip_user_id)
        ).all()
        return {int(uid): int(cnt) for uid, cnt in rows}

    def model_usage(self, vip_user_id: int, limit: int = 5) -> List[Tuple[str, int]]:
        """按模型统计成功调用次数，降序取前 limit 个。"""
        rows = self.session.execute(
            select(VipAiCallRow.model_key, func.count(VipAiCallRow.id))
            .where(
                VipAiCallRow.vip_user_id == vip_user_id,
                VipAiCallRow.status == "OK",
            )
            .group_by(VipAiCallRow.model_key)
            .order_by(func.count(VipAiCallRow.id).desc())
            .limit(limit)
        ).all()
        return [(str(k), int(c)) for k, c in rows]
