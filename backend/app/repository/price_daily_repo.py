"""日线收盘价本地积累仓储（增量更新 + 区间读取）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import PriceDailyRow


class PriceDailyRepository:
    """``price_daily`` 读写。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def coverage(self, market: str, code: str) -> Tuple[Optional[date], Optional[date]]:
        """本地已积累的日期范围 (最早, 最新)；无数据时 (None, None)。"""
        rows = self.session.execute(
            select(PriceDailyRow.trade_date)
            .where(PriceDailyRow.market == market, PriceDailyRow.code == code)
            .order_by(PriceDailyRow.trade_date)
        ).scalars().all()
        if not rows:
            return None, None
        return date.fromisoformat(rows[0]), date.fromisoformat(rows[-1])

    def load_range(self, market: str, code: str, start: date, end: date) -> Dict[date, Decimal]:
        """读本地区间内的收盘价。"""
        rows = self.session.execute(
            select(PriceDailyRow)
            .where(
                PriceDailyRow.market == market,
                PriceDailyRow.code == code,
                PriceDailyRow.trade_date >= start.isoformat(),
                PriceDailyRow.trade_date <= end.isoformat(),
            )
            .order_by(PriceDailyRow.trade_date)
        ).scalars().all()
        return {
            date.fromisoformat(r.trade_date): Decimal(r.close) for r in rows
        }

    def upsert(self, market: str, code: str, data: Dict[date, Decimal]) -> int:
        """批量写入/更新收盘价，返回写入条数。"""
        n = 0
        for day, close in data.items():
            key = day.isoformat()
            row = self.session.get(PriceDailyRow, (market, code, key))
            text = str(close)
            if row is None:
                self.session.add(
                    PriceDailyRow(market=market, code=code, trade_date=key, close=text)
                )
                n += 1
            elif row.close != text:
                row.close = text
                n += 1
        self.session.flush()
        return n
