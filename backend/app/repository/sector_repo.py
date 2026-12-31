"""板块目录 / 个股估值底座 / 板块估值序列仓储。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import delete, func, insert, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, load_only

from app.datasource.sector import StockValuationPoint
from app.domain.models import (
    DailyOhlcvRow,
    SectorBoardRow,
    SectorCatalogRow,
    SectorValuationDailyRow,
    StockValuationDailyRow,
    utcnow,
)


class SectorRepository:
    """``sector_catalog`` / ``sector_board`` / ``stock_valuation_daily`` /
    ``sector_valuation_daily`` 的读写。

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
        """记录估值序列的覆盖区间与样本数。

        覆盖区间取**并集**而不是直接赋值：增量补算只算「缺的那一段」（尾部
        增量或历史推进），若照旧无条件覆盖，补完尾部就会把 ``valuation_start``
        推到最近 400 天，历史段明明已经算过却被标成没算，下次请求又要整段
        重算一遍。
        """
        row = self.get_catalog(code)
        if row is None:
            return
        new_start = start.isoformat()
        new_end = end.isoformat()
        if row.valuation_start:
            new_start = min(row.valuation_start, new_start)
        if row.valuation_end:
            new_end = max(row.valuation_end, new_end)
        row.valuation_start = new_start
        row.valuation_end = new_end
        row.valuation_updated_at = when or utcnow()
        # 样本数保持「最近一次聚合」的语义，不做并集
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

    def calendar_dates(self, start: date, end: date) -> List[str]:
        """本地的交易日历：取上证指数（SH000001）日线日期，升序。

        用于比对估值底座 ``stock_valuation_daily`` 是否缺了中间的交易日，
        避免把周末/节假日当成缺失去反复回源。
        """
        rows = self.session.execute(
            select(DailyOhlcvRow.trade_date)
            .where(
                DailyOhlcvRow.kind == "INDEX",
                DailyOhlcvRow.code == "SH000001",
                DailyOhlcvRow.trade_date >= start.isoformat(),
                DailyOhlcvRow.trade_date <= end.isoformat(),
            )
            .order_by(DailyOhlcvRow.trade_date)
        ).scalars()
        return list(rows)

    def replace_day(self, trade_date: str, points: Sequence[StockValuationPoint]) -> int:
        """整日替换：先删该交易日旧数据，再批量插入，并让同日聚合结果失效。

        整日替换而非逐行 upsert：一天的全市场快照是一次请求拿全的，
        重跑时整日覆盖比 5000 次逐行比对快得多，且不会残留已退市股票。

        同时清掉 ``sector_valuation_daily`` 里该交易日的所有板块聚合行：
        聚合是从这里算出来的，底座一变旧结果就不再成立，必须强制重算，
        否则盘中补数/重跑之后页面会一直展示按半天数据算出的估值。

        ``board_name`` 为空/缺失的点无法归组，直接丢弃（旧结构存了 NULL
        也从不参与聚合）；板块名按需写入 ``sector_board`` 维度表并复用 id。
        """
        usable = [p for p in points if p.board_name and p.board_name.strip()]
        board_ids = self._ensure_board_ids(p.board_name for p in usable)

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
        if not usable:
            self.session.flush()
            return 0

        payload = []
        for p in usable:
            board_id = board_ids.get((p.board_name or "").strip())
            if board_id is None:
                continue
            payload.append(
                {
                    "code": p.code,
                    "trade_date": p.trade_date,
                    "board_id": board_id,
                    "pe_ttm": p.pe_ttm,
                    "pb_mrq": p.pb_mrq,
                    "total_mv": p.total_mv,
                }
            )
        self.session.execute(insert(StockValuationDailyRow), payload)
        self.session.flush()
        return len(payload)

    def _ensure_board_ids(self, names: Iterable[str]) -> Dict[str, int]:
        """按板块名取维度 id，不存在则补建（并发下靠唯一键冲突忽略兜底）。"""
        wanted = sorted({n.strip() for n in names if n and n.strip()})
        if not wanted:
            return {}

        def _fetch(keys: Sequence[str]) -> Dict[str, int]:
            rows = self.session.execute(
                select(SectorBoardRow.name, SectorBoardRow.id).where(
                    SectorBoardRow.name.in_(list(keys))
                )
            ).all()
            return {str(name): int(board_id) for name, board_id in rows}

        mapping = _fetch(wanted)
        missing = [name for name in wanted if name not in mapping]
        if not missing:
            return mapping
        if self._dialect() == "sqlite":
            stmt = sqlite_insert(SectorBoardRow).values([{"name": name} for name in missing])
            stmt = stmt.on_conflict_do_nothing(index_elements=["name"])
            self.session.execute(stmt)
        else:
            for name in missing:
                self.session.add(SectorBoardRow(name=name))
        self.session.flush()
        mapping.update(_fetch(missing))
        return mapping

    def board_names(self) -> List[str]:
        """维度表里的全部申万二级板块名（升序）。"""
        rows = self.session.execute(select(SectorBoardRow.name)).scalars()
        return sorted({x for x in rows if x})

    def load_points(
        self, boards: Sequence[str], start: date, end: date
    ) -> List[StockValuationDailyRow]:
        """读某组板块在区间内的个股估值（只取聚合需要的列）。"""
        names = [b for b in boards if b]
        if not names:
            return []
        board_ids = list(
            self.session.execute(
                select(SectorBoardRow.id).where(SectorBoardRow.name.in_(names))
            ).scalars()
        )
        if not board_ids:
            return []
        return list(
            self.session.execute(
                select(StockValuationDailyRow)
                .options(
                    load_only(
                        StockValuationDailyRow.trade_date,
                        StockValuationDailyRow.pe_ttm,
                        StockValuationDailyRow.pb_mrq,
                        StockValuationDailyRow.total_mv,
                    )
                )
                .where(
                    StockValuationDailyRow.board_id.in_(board_ids),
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
        """批量写入板块估值日序列，返回写入/更新行数。

        走 ``INSERT ... ON CONFLICT DO UPDATE`` 而不是「先按天查再逐行 add」：
        两个进程（public / admin 两个实例的后台回填）同时算同一板块时，先删后插
        之间会留下窗口，另一方的残留行会让纯 INSERT 撞主键、整轮预热回滚。
        冲突时直接覆盖，结果与「后写者胜」一致，也与先删后插的语义相同。
        """
        items = list(rows)
        if not items:
            return 0
        now = utcnow()
        payload = [
            {
                "sector_code": sector_code,
                "trade_date": str(item["trade_date"]),
                "avg_pe": _text(item.get("avg_pe")),
                "avg_pb": _text(item.get("avg_pb")),
                "weighted_pe": _text(item.get("weighted_pe")),
                "weighted_pb": _text(item.get("weighted_pb")),
                "sample_size": int(item.get("sample_size") or 0),
                "source": source,
                "updated_at": now,
            }
            for item in items
        ]
        if self._dialect() == "sqlite":
            stmt = sqlite_insert(SectorValuationDailyRow).values(payload)
            stmt = stmt.on_conflict_do_update(
                index_elements=["sector_code", "trade_date"],
                set_={
                    "avg_pe": stmt.excluded.avg_pe,
                    "avg_pb": stmt.excluded.avg_pb,
                    "weighted_pe": stmt.excluded.weighted_pe,
                    "weighted_pb": stmt.excluded.weighted_pb,
                    "sample_size": stmt.excluded.sample_size,
                    "source": stmt.excluded.source,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            self.session.execute(stmt)
        else:
            self._merge_valuation_ormented(sector_code, payload)
        self.session.flush()
        return len(items)

    def _merge_valuation_ormented(
        self, sector_code: str, payload: Sequence[Dict[str, object]]
    ) -> None:
        """非 SQLite 后端的逐行 upsert（MySQL/PG 由 SQLAlchemy 自行处理冲突策略）。"""
        dates = [str(item["trade_date"]) for item in payload]
        existing = {
            row.trade_date: row
            for row in self.session.execute(
                select(SectorValuationDailyRow).where(
                    SectorValuationDailyRow.sector_code == sector_code,
                    SectorValuationDailyRow.trade_date.in_(dates),
                )
            ).scalars()
        }
        for item in payload:
            trade_date = str(item["trade_date"])
            row = existing.get(trade_date)
            if row is None:
                row = SectorValuationDailyRow(
                    sector_code=sector_code,
                    trade_date=trade_date,
                    source=str(item["source"]),
                    updated_at=item["updated_at"],  # type: ignore[arg-type]
                )
                self.session.add(row)
            row.avg_pe = item["avg_pe"]  # type: ignore[assignment]
            row.avg_pb = item["avg_pb"]  # type: ignore[assignment]
            row.weighted_pe = item["weighted_pe"]  # type: ignore[assignment]
            row.weighted_pb = item["weighted_pb"]  # type: ignore[assignment]
            row.sample_size = int(item["sample_size"] or 0)
            row.source = str(item["source"])
            row.updated_at = item["updated_at"]  # type: ignore[assignment]

    def _dialect(self) -> str:
        """当前会话绑定的方言名；取不到时按非 SQLite 处理（走通用分支）。"""
        getter = getattr(self.session, "get_bind", None)
        if getter is None:
            return ""
        try:
            bind = getter()
        except Exception:  # noqa: BLE001 - 假会话/未绑定引擎时不该抛给业务层
            return ""
        return getattr(getattr(bind, "dialect", None), "name", "")


def _text(value: object) -> Optional[str]:
    """Decimal/数值 → 存储字符串；None 保持 None。"""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    return str(value)
