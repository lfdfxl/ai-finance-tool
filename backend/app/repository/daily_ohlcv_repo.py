"""指数/个股日线 OHLCV 本地积累仓储（增量更新 + 区间读取）。"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.datasource.turnover import OhlcvRow
from app.domain.models import DailyOhlcvRow


class DailyOhlcvRepository:
    """``daily_ohlcv`` 读写。

    Args:
        session: 数据库会话。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def coverage(self, kind: str, code: str) -> Tuple[Optional[date], Optional[date]]:
        """本地已积累的日期范围 (最早, 最新)；无数据时 (None, None)。"""
        rows = self.session.execute(
            select(DailyOhlcvRow.trade_date)
            .where(DailyOhlcvRow.kind == kind, DailyOhlcvRow.code == code)
            .order_by(DailyOhlcvRow.trade_date)
        ).scalars().all()
        if not rows:
            return None, None
        return date.fromisoformat(rows[0]), date.fromisoformat(rows[-1])

    def load_range(self, kind: str, code: str, start: date, end: date) -> List[DailyOhlcvRow]:
        """读本地区间内的日线，按日期升序。"""
        rows = self.session.execute(
            select(DailyOhlcvRow)
            .where(
                DailyOhlcvRow.kind == kind,
                DailyOhlcvRow.code == code,
                DailyOhlcvRow.trade_date >= start.isoformat(),
                DailyOhlcvRow.trade_date <= end.isoformat(),
            )
            .order_by(DailyOhlcvRow.trade_date)
        ).scalars().all()
        return list(rows)

    def upsert_many(
        self, kind: str, code: str, rows: Sequence[OhlcvRow], source: str
    ) -> int:
        """批量写入/更新日线，返回实际发生变化的行数。

        已存在的行只在数值确实变化时才写；``amount`` 用"新值优先、空值不覆盖"
        的规则，避免腾讯源（无成交额）把东财已补齐的成交额冲掉。
        """
        if not rows:
            return 0
        existing: Dict[str, DailyOhlcvRow] = {
            r.trade_date: r
            for r in self.session.execute(
                select(DailyOhlcvRow).where(
                    DailyOhlcvRow.kind == kind,
                    DailyOhlcvRow.code == code,
                    DailyOhlcvRow.trade_date.in_([x.trade_date for x in rows]),
                )
            ).scalars()
        }

        changed = 0
        for item in rows:
            row = existing.get(item.trade_date)
            if row is None:
                self.session.add(
                    DailyOhlcvRow(
                        kind=kind,
                        code=code,
                        trade_date=item.trade_date,
                        open=_text(item.open),
                        high=_text(item.high),
                        low=_text(item.low),
                        close=_text(item.close),
                        volume=_text(item.volume),
                        amount=_text(item.amount),
                        source=source,
                    )
                )
                changed += 1
                continue

            row.open = _text(item.open) or row.open
            row.high = _text(item.high) or row.high
            row.low = _text(item.low) or row.low
            row.close = _text(item.close) or row.close
            row.volume = _text(item.volume) or row.volume
            # 空值不覆盖：腾讯备份源没有成交额，不能把已有成交额抹掉
            row.amount = _text(item.amount) or row.amount
            row.source = source
            changed += 1

        self.session.flush()
        return changed

    def latest_date(self, kind: str, code: str) -> Optional[date]:
        """本地最新日期；无数据时 None。"""
        value = self.session.execute(
            select(DailyOhlcvRow.trade_date)
            .where(DailyOhlcvRow.kind == kind, DailyOhlcvRow.code == code)
            .order_by(DailyOhlcvRow.trade_date.desc())
            .limit(1)
        ).scalar_one_or_none()
        return date.fromisoformat(value) if value else None


def _text(value: Optional[Decimal]) -> Optional[str]:
    """Decimal → 存储字符串；None 保持 None（不要写成 "None"）。"""
    return None if value is None else str(value)
