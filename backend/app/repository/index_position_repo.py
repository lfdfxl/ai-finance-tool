"""指数位置底座仓储（``index_valuation_daily`` / ``treasury_yield_daily``）。"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import IndexValuationDailyRow, TreasuryYieldDailyRow

#: 来源标识片段（PE 与 PB/股息率不同源，拼在一起便于排查口径）
SRC_PE = "csindex:pe"
SRC_SNAPSHOT = "csindex:snapshot"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _merge_source(*parts: Optional[str]) -> str:
    """按实际写入的字段拼出来源标识。"""
    seen: List[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return "+".join(seen) if seen else SRC_PE


class IndexValuationRepository:
    """``index_valuation_daily`` 数据访问。

    写入是**合并**语义：PE 历史与 PB/股息率快照来自两个接口，
    各自只覆盖自己的列，谁也不会把对方的列清空。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def _existing(self, index_code: str) -> Dict[str, IndexValuationDailyRow]:
        rows = self.session.execute(
            select(IndexValuationDailyRow).where(
                IndexValuationDailyRow.index_code == index_code
            )
        ).scalars()
        return {row.trade_date: row for row in rows}

    def upsert_pe_history(
        self, index_code: str, points: Sequence[Tuple[str, Decimal]]
    ) -> int:
        """写入 PE 历史，返回**实际发生变更**的行数。

        未变化的行直接跳过：每次回源都会带回全历史，逐行重写既慢又会把
        ``updated_at`` 全部刷新，掩盖真正的更新时点。

        Args:
            index_code: 指数代码。
            points: ``(交易日, PE)`` 序列。
        """
        existing = self._existing(index_code)
        now = _now()
        written = 0
        for day, pe in points:
            row = existing.get(day)
            if row is None:
                self.session.add(
                    IndexValuationDailyRow(
                        index_code=index_code,
                        trade_date=day,
                        pe_ttm=pe,
                        source=SRC_PE,
                        updated_at=now,
                    )
                )
                written += 1
                continue
            if row.pe_ttm == pe:
                continue
            row.pe_ttm = pe
            row.source = _merge_source(SRC_PE, SRC_SNAPSHOT if row.pb is not None or row.dividend_yield is not None else None)
            row.updated_at = now
            written += 1
        if written:
            self.session.flush()
        return written

    def upsert_snapshot(
        self,
        rows: Sequence[Tuple[str, str, Optional[Decimal], Optional[Decimal]]],
    ) -> int:
        """写入当日快照的 PB / 股息率，返回实际发生变更的行数。

        Args:
            rows: ``(指数代码, 交易日, PB, 股息率)`` 序列。
        """
        written = 0
        now = _now()
        for code, day, pb, dy in rows:
            row = self.session.get(IndexValuationDailyRow, (code, day))
            if row is None:
                self.session.add(
                    IndexValuationDailyRow(
                        index_code=code,
                        trade_date=day,
                        pb=pb,
                        dividend_yield=dy,
                        source=SRC_SNAPSHOT,
                        updated_at=now,
                    )
                )
                written += 1
                continue
            if row.pb == pb and row.dividend_yield == dy:
                continue
            row.pb = pb
            row.dividend_yield = dy
            row.source = _merge_source(SRC_PE if row.pe_ttm is not None else None, SRC_SNAPSHOT)
            row.updated_at = now
            written += 1
        if written:
            self.session.flush()
        return written

    def load_series(self, index_code: str) -> List[IndexValuationDailyRow]:
        """取某指数全部已落库记录，按日期升序。"""
        return list(
            self.session.execute(
                select(IndexValuationDailyRow)
                .where(IndexValuationDailyRow.index_code == index_code)
                .order_by(IndexValuationDailyRow.trade_date.asc())
            ).scalars()
        )

    def latest_date(self, index_code: str) -> Optional[str]:
        """已落库的最新交易日；无数据返回 None。"""
        row = self.session.execute(
            select(IndexValuationDailyRow.trade_date)
            .where(IndexValuationDailyRow.index_code == index_code)
            .order_by(IndexValuationDailyRow.trade_date.desc())
            .limit(1)
        ).first()
        return row[0] if row else None


class TreasuryYieldRepository:
    """``treasury_yield_daily`` 数据访问。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert_many(self, points: Iterable[Tuple[str, Decimal]], source: str) -> int:
        """批量写入 10 年期国债收益率，返回实际发生变更的行数。"""
        existing = {
            row.trade_date: row
            for row in self.session.execute(select(TreasuryYieldDailyRow)).scalars()
        }
        now = _now()
        written = 0
        for day, value in points:
            row = existing.get(day)
            if row is None:
                self.session.add(
                    TreasuryYieldDailyRow(
                        trade_date=day, yield_10y=value, source=source, updated_at=now
                    )
                )
                written += 1
                continue
            if row.yield_10y == value:
                continue
            row.yield_10y = value
            row.source = source
            row.updated_at = now
            written += 1
        if written:
            self.session.flush()
        return written

    def load_all(self) -> List[TreasuryYieldDailyRow]:
        """取全部已落库记录，按日期升序。"""
        return list(
            self.session.execute(
                select(TreasuryYieldDailyRow).order_by(TreasuryYieldDailyRow.trade_date.asc())
            ).scalars()
        )

    def latest(self) -> Optional[TreasuryYieldDailyRow]:
        """最新一条记录；无数据返回 None。"""
        return self.session.execute(
            select(TreasuryYieldDailyRow)
            .order_by(TreasuryYieldDailyRow.trade_date.desc())
            .limit(1)
        ).scalar_one_or_none()

    def on_or_before(self, day: str) -> Optional[TreasuryYieldDailyRow]:
        """不晚于 ``day`` 的最新一条记录；没有则返回 None。"""
        return self.session.execute(
            select(TreasuryYieldDailyRow)
            .where(TreasuryYieldDailyRow.trade_date <= day)
            .order_by(TreasuryYieldDailyRow.trade_date.desc())
            .limit(1)
        ).scalar_one_or_none()
