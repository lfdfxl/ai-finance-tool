"""参考指数日线仓储。"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.domain.models import IndexDaily


class IndexDailyRepository:
    """``index_daily`` 表数据访问。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def fetch_range(self, code: str) -> List[IndexDaily]:
        """取某指数全部已缓存日线，按日期升序。"""
        return list(
            self.session.execute(
                select(IndexDaily)
                .where(IndexDaily.index_code == code)
                .order_by(IndexDaily.trade_date.asc())
            ).scalars()
        )

    def latest_date(self, code: str) -> Optional[datetime]:
        row = self.session.execute(
            select(IndexDaily.trade_date)
            .where(IndexDaily.index_code == code)
            .order_by(IndexDaily.trade_date.desc())
            .limit(1)
        ).first()
        return row[0] if row else None

    def bulk_upsert(
        self, code: str, rows: Sequence[Tuple[datetime, Optional[object]]]
    ) -> int:
        """批量写入，同 (指数, 日期) 覆盖更新。"""
        existing = {
            r.trade_date: r
            for r in self.session.execute(
                select(IndexDaily).where(IndexDaily.index_code == code)
            ).scalars()
        }
        for day, close in rows:
            row = existing.get(day)
            if row is None:
                self.session.add(
                    IndexDaily(index_code=code, trade_date=day, close_price=close)
                )
            else:
                row.close_price = close
        self.session.flush()
        return len(rows)
