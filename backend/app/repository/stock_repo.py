"""股票仓储。

用途: 封装 stocks 表的读写，含幂等 upsert。
模块: repository.stock_repo
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy, app.domain.models
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.domain.models import Stock, utcnow


class StockRepository:
    """``stocks`` 表数据访问对象。

    Args:
        session: ORM 会话。

    Example:
        >>> repo = StockRepository(session)  # doctest: +SKIP
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_by_market_code(self, market: str, code: str) -> Optional[Stock]:
        """按 (market, code) 精确查询。

        Args:
            market: 市场字符串。
            code: 证券代码。

        Returns:
            Stock 实例或 None。
        """
        stmt = select(Stock).where(Stock.market == market, Stock.code == code)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_id(self, stock_id: int) -> Optional[Stock]:
        """按主键查询。"""
        return self.session.get(Stock, stock_id)

    def upsert(
        self,
        market: str,
        code: str,
        name: str,
        currency: str,
        pinyin: Optional[str] = None,
        status: str = "ACTIVE",
    ) -> Stock:
        """幂等写入股票基础信息。

        已存在则更新名称/拼音/币种，不存在则插入。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称。
            currency: 交易币种。
            pinyin: 拼音首字母。
            status: 状态。

        Returns:
            持久化后的 Stock 实例。

        Example:
            >>> s = repo.upsert("A_SHARE", "600000", "浦发银行", "CNY", "PFYH")  # doctest: +SKIP
        """
        existing = self.get_by_market_code(market, code)
        if existing is not None:
            changed = False
            if name and existing.name != name:
                existing.name = name
                changed = True
            if pinyin and existing.pinyin != pinyin:
                existing.pinyin = pinyin
                changed = True
            if currency and existing.currency != currency:
                existing.currency = currency
                changed = True
            if status and existing.status != status:
                existing.status = status
                changed = True
            if changed:
                existing.updated_at = utcnow()
                self.session.flush()
            return existing

        stock = Stock(
            market=market,
            code=code,
            name=name,
            pinyin=pinyin,
            currency=currency,
            status=status,
            updated_at=utcnow(),
        )
        self.session.add(stock)
        self.session.flush()
        return stock

    def search_local(self, keyword: str, market: Optional[str], limit: int) -> Sequence[Stock]:
        """在本地已缓存的股票中做模糊匹配（用于离线兜底）。

        匹配规则：代码前缀 / 名称包含 / 拼音前缀，三者取并集后按代码排序。

        Args:
            keyword: 关键字。
            market: 市场过滤，None 表示不限。
            limit: 返回上限。

        Returns:
            Stock 列表。
        """
        kw = keyword.strip()
        if not kw:
            return []
        pattern = f"%{kw}%"
        conds = [
            Stock.code.like(f"{kw}%"),
            Stock.name.like(pattern),
            func.upper(Stock.pinyin).like(f"{kw.upper()}%"),
        ]
        stmt = select(Stock).where(or_(*conds))
        if market:
            stmt = stmt.where(Stock.market == market)
        stmt = stmt.order_by(Stock.code).limit(limit)
        return list(self.session.execute(stmt).scalars().all())

    def count(self) -> int:
        """股票总数。"""
        return int(self.session.execute(select(func.count(Stock.id))).scalar_one())
