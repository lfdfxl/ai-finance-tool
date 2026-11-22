"""分红事件长期库仓储（全历史 upsert，不删旧记录）。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, List, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.dividend import DividendEvent
from app.domain.models import DividendEventRow

SOURCE = "eastmoney:RPT_SHAREBONUS_DET"


class DividendEventRepository:
    """``dividend_events`` 读写。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def load(self, code: str) -> List[DividendEvent]:
        """读一只股票的全部分红事件（按除息日升序）。"""
        rows = self.session.execute(
            select(DividendEventRow)
            .where(DividendEventRow.code == code)
            .order_by(DividendEventRow.ex_date)
        ).scalars().all()
        return [
            DividendEvent(
                ex_date=date.fromisoformat(r.ex_date),
                report_date=date.fromisoformat(r.report_date),
                per_share=Decimal(r.per_share),
            )
            for r in rows
        ]

    def upsert(self, code: str, events: List[DividendEvent]) -> int:
        """写入或更新事件，返回实际变更条数（金额未变则跳过）。"""
        existing: Dict[Tuple[str, str], DividendEventRow] = {
            (r.ex_date, r.report_date): r
            for r in self.session.execute(
                select(DividendEventRow).where(DividendEventRow.code == code)
            ).scalars().all()
        }
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        changed = 0
        for e in events:
            key = (e.ex_date.isoformat(), e.report_date.isoformat())
            amount = str(e.per_share)
            row = existing.get(key)
            if row is None:
                self.session.add(
                    DividendEventRow(
                        code=code, ex_date=key[0], report_date=key[1],
                        per_share=amount, source=SOURCE, updated_at=now,
                    )
                )
                changed += 1
            elif row.per_share != amount:
                row.per_share = amount
                row.updated_at = now
                changed += 1
        self.session.flush()
        return changed
