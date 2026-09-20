"""搜索服务。

用途: 编排「上游搜索 -> 本地落库 -> 返回候选」流程。
模块: service.search_service
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: app.datasource.registry, app.repository.stock_repo
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from sqlalchemy.orm import Session

from app.datasource.registry import ProviderRegistry
from app.domain.enums import Market
from app.dto.stock import StockBrief, StockSearchQuery
from app.repository.stock_repo import StockRepository

logger = logging.getLogger(__name__)


class SearchService:
    """股票搜索业务逻辑。

    Args:
        registry: 数据源注册表。
    """

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry

    def search(self, session: Session, query: StockSearchQuery) -> Tuple[List[StockBrief], List[str]]:
        """执行搜索并把命中标的写入本地 stocks 表。

        Args:
            session: ORM 会话（由调用方管理事务）。
            query: 已校验的查询参数。

        Returns:
            ``(候选列表, 警告列表)``。上游全部不可用时返回本地缓存结果，
            本地也为空则返回空列表（由 controller 决定是否报错）。
        """
        market: Optional[Market] = None if query.market == "ALL" else Market(query.market)

        hits, warnings, _any_available = self.registry.search(query.q, market, query.limit)

        if not hits:
            # 上游不可用/无结果时，用本地已缓存标的兜底，保证弱网可用
            repo = StockRepository(session)
            local = repo.search_local(query.q, market.value if market else None, query.limit)
            if local:
                warnings.append("上游不可用，以下结果来自本地缓存")
                return [
                    StockBrief(
                        market=s.market, code=s.code, name=s.name,
                        pinyin=s.pinyin, currency=s.currency, source="local-cache",
                    )
                    for s in local
                ], warnings
            return [], warnings

        repo = StockRepository(session)
        items: list[StockBrief] = []
        for hit in hits:
            repo.upsert(
                market=hit.market.value,
                code=hit.code,
                name=hit.name,
                currency=hit.currency,
                pinyin=hit.pinyin,
            )
            items.append(StockBrief(
                market=hit.market, code=hit.code, name=hit.name,
                pinyin=hit.pinyin, currency=hit.currency, source=hit.source,
            ))
        return items, warnings
