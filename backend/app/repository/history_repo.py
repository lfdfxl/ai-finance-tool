"""搜索历史仓储。

用途: 封装 search_histories 表的去重写入、倒序读取与超限裁剪。
模块: repository.history_repo
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy, app.domain.models

隐私约定:
    - 只保存匿名 client_id（前端 UUID4）与标的信息，不保存 IP、UA、账号。
    - 裁剪策略：同一 client_id 去重后仅保留最近 N 条，超出部分物理删除。
"""

from __future__ import annotations

from typing import List, Optional, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.domain.models import SearchHistory, utcnow


class SearchHistoryRepository:
    """``search_histories`` 表数据访问对象。

    Args:
        session: ORM 会话。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert(
        self,
        client_id: str,
        market: str,
        code: str,
        name: str,
        stock_id: Optional[int],
        keep: int,
    ) -> SearchHistory:
        """幂等写入一条搜索历史并裁剪超限记录。

        同一 (client_id, market, code) 已存在时刷新 ``searched_at`` 并移到最前，
        而不是插入重复行。

        Args:
            client_id: 匿名客户端 ID。
            market: 市场。
            code: 证券代码。
            name: 证券简称。
            stock_id: 关联股票主键，可为 None。
            keep: 保留条数上限。

        Returns:
            写入后的记录。

        Example:
            >>> item = repo.upsert("c-1", "A_SHARE", "600000", "浦发银行", 1, 20)  # doctest: +SKIP
        """
        stmt = select(SearchHistory).where(
            SearchHistory.client_id == client_id,
            SearchHistory.market == market,
            SearchHistory.code == code,
        )
        existing = self.session.execute(stmt).scalar_one_or_none()

        now = utcnow()
        if existing is not None:
            existing.name = name
            existing.searched_at = now
            if stock_id is not None:
                existing.stock_id = stock_id
            self.session.flush()
            record = existing
        else:
            record = SearchHistory(
                client_id=client_id,
                market=market,
                code=code,
                name=name,
                stock_id=stock_id,
                searched_at=now,
            )
            self.session.add(record)
            self.session.flush()

        self._trim(client_id, keep)
        return record

    def _trim(self, client_id: str, keep: int) -> int:
        """只保留最近 ``keep`` 条历史，删除更早的记录。

        Args:
            client_id: 匿名客户端 ID。
            keep: 保留条数。

        Returns:
            删除的行数。
        """
        if keep <= 0:
            return 0
        sub = (
            select(SearchHistory.id)
            .where(SearchHistory.client_id == client_id)
            .order_by(SearchHistory.searched_at.desc(), SearchHistory.id.desc())
            .limit(keep)
        )
        keep_ids = list(self.session.execute(sub).scalars().all())
        if not keep_ids:
            return 0
        stmt = delete(SearchHistory).where(
            SearchHistory.client_id == client_id,
            SearchHistory.id.not_in(keep_ids),
        )
        result = self.session.execute(stmt)
        self.session.flush()
        return int(result.rowcount or 0)

    def list_recent(self, client_id: str, limit: int) -> Sequence[SearchHistory]:
        """按搜索时间倒序返回最近的若干条。

        Args:
            client_id: 匿名客户端 ID。
            limit: 返回条数。

        Returns:
            SearchHistory 列表。
        """
        stmt = (
            select(SearchHistory)
            .where(SearchHistory.client_id == client_id)
            .order_by(SearchHistory.searched_at.desc(), SearchHistory.id.desc())
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars().all())

    def count(self, client_id: str) -> int:
        """该 clientId 的历史总数。"""
        stmt = select(func.count(SearchHistory.id)).where(SearchHistory.client_id == client_id)
        return int(self.session.execute(stmt).scalar_one())

    def delete_one(self, client_id: str, market: str, code: str) -> int:
        """删除该 clientId 下指定标的的一条历史。

        只按 ``(client_id, market, code)`` 定位，保证用户只能删自己身份下、
        指定的那一条记录，不会误删同代码的其他市场或别人的记录。

        Args:
            client_id: 匿名客户端 ID。
            market: 市场。
            code: 证券代码。

        Returns:
            删除行数（0 表示记录不存在）。
        """
        stmt = delete(SearchHistory).where(
            SearchHistory.client_id == client_id,
            SearchHistory.market == market,
            SearchHistory.code == code,
        )
        result = self.session.execute(stmt)
        self.session.flush()
        return int(result.rowcount or 0)

    def clear(self, client_id: str) -> int:
        """清空该 clientId 的历史。

        Args:
            client_id: 匿名客户端 ID。

        Returns:
            删除行数。
        """
        stmt = delete(SearchHistory).where(SearchHistory.client_id == client_id)
        result = self.session.execute(stmt)
        self.session.flush()
        return int(result.rowcount or 0)
