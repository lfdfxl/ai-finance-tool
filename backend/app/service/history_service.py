"""搜索历史服务。

用途: 编排匿名搜索历史的写入、裁剪与读取。
模块: service.history_service
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: app.repository.history_repo, app.repository.stock_repo
"""

from __future__ import annotations

from typing import List, Tuple

from sqlalchemy.orm import Session

from app.domain.enums import Market
from app.dto.stock import (
    SearchHistoryCreate,
    SearchHistoryItem,
    SearchHistoryQuery,
)
from app.repository.history_repo import SearchHistoryRepository
from app.repository.stock_repo import StockRepository


class SearchHistoryService:
    """搜索历史业务逻辑。

    Args:
        keep_limit: 每个 clientId 保留的历史条数上限。
    """

    def __init__(self, keep_limit: int = 20) -> None:
        self.keep_limit = keep_limit

    def record(self, session: Session, payload: SearchHistoryCreate) -> SearchHistoryItem:
        """记录一次搜索（幂等去重 + 超限裁剪）。

        Args:
            session: ORM 会话。
            payload: 已校验的请求体。

        Returns:
            写入后的历史条目。
        """
        stock_repo = StockRepository(session)
        stock = stock_repo.get_by_market_code(payload.market, payload.code)
        stock_id = stock.id if stock else None

        repo = SearchHistoryRepository(session)
        record = repo.upsert(
            client_id=payload.clientId,
            market=payload.market,
            code=payload.code,
            name=payload.name,
            stock_id=stock_id,
            keep=self.keep_limit,
        )
        return SearchHistoryItem(
            market=record.market,
            code=record.code,
            name=record.name,
            searchedAt=record.searched_at,
        )

    def remove(self, session: Session, client_id: str, market: str, code: str) -> int:
        """删除一条搜索历史。

        显式提交，保证用户删完立刻刷新时读到的是删除后的结果
        （FastAPI 的 yield 依赖清理发生在响应发送之后）。

        Args:
            session: ORM 会话。
            client_id: 匿名客户端 ID。
            market: 市场。
            code: 证券代码。

        Returns:
            删除行数（0 表示记录不存在）。
        """
        if not client_id or not market or not code:
            return 0
        deleted = SearchHistoryRepository(session).delete_one(client_id, market, code)
        session.commit()
        return deleted

    def list_recent(
        self, session: Session, query: SearchHistoryQuery
    ) -> Tuple[List[SearchHistoryItem], int]:
        """读取最近的历史记录。

        Args:
            session: ORM 会话。
            query: 已校验的查询参数。

        Returns:
            ``(条目列表, 该用户历史总数)``。
        """
        repo = SearchHistoryRepository(session)
        rows = repo.list_recent(query.clientId, query.limit)
        total = repo.count(query.clientId)
        items = [
            SearchHistoryItem(
                market=r.market, code=r.code, name=r.name, searchedAt=r.searched_at
            )
            for r in rows
        ]
        return items, total
