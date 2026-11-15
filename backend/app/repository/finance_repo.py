"""财报指标缓存仓储。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import FinanceIndicatorCache


class FinanceCacheRepository:
    """``finance_indicator_cache`` 读写。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, code: str) -> Optional[FinanceIndicatorCache]:
        """按证券代码取缓存行（不存在返回 None）。"""
        return self.session.execute(
            select(FinanceIndicatorCache).where(FinanceIndicatorCache.code == code)
        ).scalar_one_or_none()

    def save(self, code: str, payload: str) -> None:
        """写入/覆盖缓存（按主键 upsert）。"""
        row = self.session.get(FinanceIndicatorCache, code)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if row is None:
            self.session.add(
                FinanceIndicatorCache(code=code, payload=payload, updated_at=now)
            )
        else:
            row.payload = payload
            row.updated_at = now
        self.session.flush()
