"""市场级 / 慢变数据的通用 JSON 缓存仓储。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.models import MarketCache


class MarketCacheRepository:
    """``market_cache`` 读写（key -> JSON，TTL 由调用方给）。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, key: str, ttl_hours: float) -> Optional[Any]:
        """取未过期的缓存值；过期或不存在返回 None。"""
        row = self.session.execute(
            select(MarketCache).where(MarketCache.cache_key == key)
        ).scalar_one_or_none()
        if row is None:
            return None
        age = datetime.now(timezone.utc).replace(tzinfo=None) - row.updated_at
        if age > timedelta(hours=ttl_hours):
            return None
        try:
            return json.loads(row.payload)
        except ValueError:
            return None

    def put(self, key: str, payload: Any) -> None:
        """写入/覆盖缓存（upsert）。"""
        row = self.session.get(MarketCache, key)
        text = json.dumps(payload, ensure_ascii=False)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if row is None:
            self.session.add(MarketCache(cache_key=key, payload=text, updated_at=now))
        else:
            row.payload = text
            row.updated_at = now
        self.session.flush()

    def delete(self, key: str) -> None:
        """删除缓存键（不存在时静默返回）。

        用于主动释放互斥标记：只靠 TTL 回收会让跑完的任务把锁多占十几分钟。
        """
        row = self.session.get(MarketCache, key)
        if row is not None:
            self.session.delete(row)
            self.session.flush()

    def delete_prefix(self, prefix: str) -> int:
        """按前缀批量删除缓存键，返回删除行数。

        用于让「派生结果」随上游变化整体失效：底座补进新数据后，之前算不出
        估值而记下的空结果标记全部作废，否则那些板块会一直显示「无样本」。
        """
        result = self.session.execute(
            delete(MarketCache).where(MarketCache.cache_key.startswith(prefix))
        )
        self.session.flush()
        return int(result.rowcount or 0)
