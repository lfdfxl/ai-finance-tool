"""板块目录 / 个股估值底座 / 板块估值序列仓储。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session, load_only

from app.datasource.sector import StockValuationPoint
from app.domain.models import (
    SectorCatalogRow,
    SectorValuationDailyRow,
    StockValuationDailyRow,
    utcnow,
)


class SectorRepository:
    """``sector_catalog`` / ``stock_valuation_daily`` / ``sector_valuation_daily`` 的读写。

    Args:
        session: ORM 会话（事务边界由调用方管理）。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------ 目录
    def list_catalog(self) -> List[SectorCatalogRow]:
        """按同花顺顺序返回全部行业。"""
        return list(
            self.session.execute(
                select(SectorCatalogRow).order_by(
                    SectorCatalogRow.sort_order, SectorCatalogRow.code
                )
            ).scalars()
        )

    def get_catalog(self, code: str) -> Optional[SectorCatalogRow]:
        """按代码取单个行业。"""
        return self.session.get(SectorCatalogRow, code)

    def upsert_catalog(self, items: Sequence[Tuple[str, str, str]]) -> int:
        """写入/更新行业目录，返回新增数量。

        Args:
            items: ``(code, name, sw_boards)`` 序列，顺序即展示顺序；
                ``sw_boards`` 为对应申万二级板块名，逗号分隔，空串表示无对应。
        """
        existing = {
            row.code: row
            for row in self.session.execute(select(SectorCatalogRow)).scalars()
        }
        added = 0
        for index, (code, name, sw_boards) in enumerate(items):
            row = existing.get(code)
            if row is None:
                self.session.add(
                    SectorCatalogRow(
                        code=code,
                        name=name,
                        sort_order=index,
                        sw_boards=sw_boards,
                    )
                )
                added += 1
            else:
                row.name = name
                row.sort_order = index
                row.sw_boards = sw_boards
                row.updated_at = utcnow()
        self.session.flush()
        return added

    def mark_valuation(
        self,
        code: str,
        start: date,
        end: date,
        sample_size: int,
        when: Optional[datetime] = None,
    ) -> None:
        """记录估值序列的覆盖区间与样本数。"""
        row = self.get_catalog(code)
        if row is not None:
            row.valuation_start = start.isoformat()
            row.valuation_end = end.isoformat()
            row.valuation_updated_at = when or utcnow()
            row.valuation_sample_size = sample_size
            self.session.flush()

    # -------------------------------------------------------- 个股估值底座
    def valuation_coverage(self) -> Tuple[Optional[str], Optional[str]]:
        """本地个股估值底座的日期范围 (最早, 最新)；空表时 (None, None)。"""
        row = self.session.execute(
            select(
                func.min(StockValuationDailyRow.trade_date),
                func.max(StockValuationDailyRow.trade_date),
            )
        ).one()
        return (row[0], row[1]) if row and row[0] else (None, None)

    def existing_dates(self, start: date, end: date) -> Set[str]:
        """区间内已有数据的交易日集合（用于跳过重复回填）。"""
        rows = self.session.execute(
            select(StockValuationDailyRow.trade_date)
            .where(
                StockValuationDailyRow.trade_date >= start.isoformat(),
                StockValuationDailyRow.trade_date <= end.isoformat(),
            )
            .distinct()
        ).scalars()
        return set(rows)

    def replace_day(self, trade_date: str, points: Sequence[StockValuationPoint]) -> int:
        """整日替换：先删该交易日旧数据，再批量插入，并让同日聚合结果失效。

        整日替换而非逐行 upsert：一天的全市场快照是一次请求拿全的，
        重跑时整日覆盖比 5000 次逐行比对快得多，且不会残留已退市股票。

        同时清掉 ``sector_valuation_daily`` 里该交易日的所有板块聚合行：
        聚合是从这里算出来的，底座一变旧结果就不再成立，必须强制重算，
        否则盘中补数/重跑之后页面会一直展示按半天数据算出的估值。
        """
        self.session.execute(
            delete(StockValuationDailyRow).where(
                StockValuationDailyRow.trade_date == trade_date
            )
        )
        self.session.execute(
            delete(SectorValuationDailyRow).where(
                SectorValuationDailyRow.trade_date == trade_date
            )
        )
        if not points:
            self.session.flush()
            return 0
        now = utcnow()
        self.session.execute(
            insert(StockValuationDailyRow),
            [
                {
                    "code": p.code,
                    "trade_date": p.trade_date,
                    "board_name": p.board_name,
                    "stock_name": p.stock_name,
                    "pe_ttm": p.pe_ttm,
                    "pb_mrq": p.pb_mrq,
                    "total_mv": p.total_mv,
                    "updated_at": now,
                }
                for p in points
            ],
        )
        self.session.flush()
        return len(points)

    def board_names(self) -> List[str]:
        """底座里出现过的全部 ``BOARD_NAME``（申万二级口径）。"""
        rows = self.session.execute(
            select(StockValuationDailyRow.board_name)
            .where(StockValuationDailyRow.board_name.is_not(None))
            .distinct()
        ).scalars()
        return sorted({x for x in rows if x})

    def load_points(
        self, boards: Sequence[str], start: date, end: date
    ) -> List[StockValuationDailyRow]:
        """读某组板块在区间内的个股估值（只取聚合需要的列）。"""
        if not boards:
            return []
        return list(
            self.session.execute(
                select(StockValuationDailyRow)
                .options(
                    load_only(
                        StockValuationDailyRow.trade_date,
                        StockValuationDailyRow.board_name,
                        StockValuationDailyRow.pe_ttm,
                        StockValuationDailyRow.pb_mrq,
                        StockValuationDailyRow.total_mv,
                    )
                )
                .where(
                    StockValuationDailyRow.board_name.in_(list(boards)),
                    StockValuationDailyRow.trade_date >= start.isoformat(),
                    StockValuationDailyRow.trade_date <= end.isoformat(),
                )
                .order_by(StockValuationDailyRow.trade_date)
            ).scalars()
        )

    # ------------------------------------------------------------ 板块估值序列
    def load_valuation_range(
        self, sector_code: str, start: date, end: date
    ) -> List[SectorValuationDailyRow]:
        """读板块估值日序列，按日期升序。"""
        return list(
            self.session.execute(
                select(SectorValuationDailyRow)
                .where(
                    SectorValuationDailyRow.sector_code == sector_code,
                    SectorValuationDailyRow.trade_date >= start.isoformat(),
                    SectorValuationDailyRow.trade_date <= end.isoformat(),
                )
                .order_by(SectorValuationDailyRow.trade_date)
            ).scalars()
        )

    def clear_valuation_range(self, sector_code: str, start: date, end: date) -> int:
        """删除区间内的旧聚合结果（重算前调用）。"""
        result = self.session.execute(
            delete(SectorValuationDailyRow).where(
                SectorValuationDailyRow.sector_code == sector_code,
                SectorValuationDailyRow.trade_date >= start.isoformat(),
                SectorValuationDailyRow.trade_date <= end.isoformat(),
            )
        )
        self.session.flush()
        return int(result.rowcount or 0)

    def upsert_valuation(
        self, sector_code: str, rows: Iterable[Dict[str, object]], source: str
    ) -> int:
        """批量写入板块估值日序列，返回写入/更新行数。"""
        items = list(rows)
        if not items:
            return 0
        dates = [str(item["trade_date"]) for item in items]
        existing = {
            row.trade_date: row
            for row in self.session.execute(
                select(SectorValuationDailyRow).where(
                    SectorValuationDailyRow.sector_code == sector_code,
                    SectorValuationDailyRow.trade_date.in_(dates),
                )
            ).scalars()
        }
        now = utcnow()
        for item in items:
            trade_date = str(item["trade_date"])
            row = existing.get(trade_date)
            if row is None:
                row = SectorValuationDailyRow(
                    sector_code=sector_code,
                    trade_date=trade_date,
                    source=source,
                    updated_at=now,
                )
                self.session.add(row)
            row.avg_pe = _text(item.get("avg_pe"))
            row.avg_pb = _text(item.get("avg_pb"))
            row.weighted_pe = _text(item.get("weighted_pe"))
            row.weighted_pb = _text(item.get("weighted_pb"))
            row.sample_size = int(item.get("sample_size") or 0)
            row.source = source
            row.updated_at = now
        self.session.flush()
        return len(items)


def _text(value: object) -> Optional[str]:
    """Decimal/数值 → 存储字符串；None 保持 None。"""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    return str(value)
