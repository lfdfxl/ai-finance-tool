"""基金模块仓储。

用途: 封装 funds / fund_nav / fund_nav_coverage 三张表的访问。
模块: repository.fund_repo
作者: WorkBuddy
创建/更新时间: 2026-11-08
依赖: sqlalchemy, app.domain.models

设计:
    - 三个仓储均只负责数据访问，不发起 HTTP、不计算指标。
    - 与股票模块完全隔离：基金不写 stocks / daily_metrics / metrics_coverage，
      避免 6 位基金代码撞进 A 股命名空间。
    - ``mark()`` 的三条合并规则与 ``MetricsCoverageRepository`` 完全一致，
      尤其「不相交不合并」，否则会把从未取过数的空档虚报为已覆盖。
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session

from app.domain.fund_event import FundEvent
from app.domain.models import (
    Fund,
    FundEventRow,
    FundNav,
    FundNavCoverage,
    FundProfileRow,
    FundSearchHistory,
)

#: 一条净值记录：日期 + 单位净值 + 累计净值 + 复权净值 + 日增长率
NavRow = Tuple[datetime, Optional[float], Optional[float], Optional[float], Optional[float]]


class FundRepository:
    """``funds`` 档案表。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, code: str) -> Optional[Fund]:
        """按代码取基金档案。"""
        return self.session.get(Fund, code)

    def upsert(
        self,
        code: str,
        name: str,
        pinyin: str = "",
        pinyin_full: str = "",
        category: str = "",
    ) -> Fund:
        """新增或更新档案（按主键 code）。

        Args:
            code: 6 位基金代码。
            name: 基金简称。
            pinyin: 拼音首字母。
            pinyin_full: 全拼。
            category: 基金分类。

        Returns:
            落库后的 ``Fund`` 实例。
        """
        row = self.get(code)
        if row is None:
            row = Fund(
                code=code,
                name=name,
                pinyin=pinyin,
                pinyin_full=pinyin_full,
                category=category,
            )
            self.session.add(row)
        else:
            row.name = name
            row.pinyin = pinyin
            row.pinyin_full = pinyin_full
            row.category = category
        self.session.flush()
        return row

    def bulk_upsert(self, entries: Iterable[Tuple[str, str, str, str, str]]) -> int:
        """批量写入基金清单（本地搜索的离线兜底数据源）。

        Args:
            entries: ``(code, pinyin, name, category, pinyin_full)`` 序列。

        Returns:
            实际写入条数。
        """
        count = 0
        for code, pinyin, name, category, pinyin_full in entries:
            self.upsert(code, name, pinyin, pinyin_full, category)
            count += 1
        return count

    def search_local(
        self, keyword: str, limit: int = 10, category: Optional[str] = None
    ) -> Tuple[List[Fund], int]:
        """在本地已缓存档案里做**同样的模糊词搜索**并返回总命中数。

        上游清单不可用时的降级路径，必须和在线搜索用同一套评分函数，
        否则用户会遇到「断网后连刚看过的基金都搜不出来」。
        """
        from app.datasource.fund import fuzzy_match_score, tokenize
        from app.domain.fund_category import filter_entries

        tokens = tokenize(keyword)
        if not tokens:
            return [], 0
        rows = list(self.session.execute(select(Fund)).scalars())
        if category and category != "ALL":
            rows = filter_entries(rows, category)
        scored: List[Tuple[int, int, str, Fund]] = []
        for f in rows:
            matched = fuzzy_match_score(
                f.code, f.name, f.pinyin, f.pinyin_full, f.category, tokens
            )
            if matched is None:
                continue
            scored.append((matched[0], len(f.name), f.code, f))
        scored.sort(key=lambda row: (-row[0], row[1], row[2]))
        return [row[3] for row in scored[:limit]], len(scored)


class FundNavRepository:
    """``fund_nav`` 净值表。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def fetch_range(
        self, code: str, start: datetime, end: datetime
    ) -> List[FundNav]:
        """取区间内的净值行，按日期升序。

        Args:
            code: 基金代码。
            start: 起点（含）。
            end: 终点（含）。

        Returns:
            ``FundNav`` 列表。
        """
        return list(
            self.session.execute(
                select(FundNav)
                .where(
                    and_(
                        FundNav.fund_code == code,
                        FundNav.trade_date >= start,
                        FundNav.trade_date <= end,
                    )
                )
                .order_by(FundNav.trade_date.asc())
            ).scalars()
        )

    def fetch_all(self, code: str) -> List[FundNav]:
        """取某基金全部已缓存净值行（用于计算长周期均线）。

        均线 MA250 需要的历史点会超出用户当前选择的窗口，
        因此计算时不能只读窗口内的数据。
        """
        return list(
            self.session.execute(
                select(FundNav)
                .where(FundNav.fund_code == code)
                .order_by(FundNav.trade_date.asc())
            ).scalars()
        )

    def latest_date(self, code: str) -> Optional[datetime]:
        """最新净值日期；无任何行时返回 None。"""
        row = self.session.execute(
            select(FundNav.trade_date)
            .where(FundNav.fund_code == code)
            .order_by(FundNav.trade_date.desc())
            .limit(1)
        ).first()
        return row[0] if row else None

    def bulk_upsert(self, code: str, rows: Sequence[NavRow]) -> int:
        """批量写入净值，同 (基金, 日期) 覆盖更新。

        Args:
            code: 基金代码。
            rows: ``(日期, 单位净值, 累计净值, 复权净值, 日增长率)`` 序列。

        Returns:
            写入条数。
        """
        # 一次取回已有行，避免对上千条净值逐条 SELECT（首次全历史约 4000 行）。
        existing = {
            r.trade_date: r
            for r in self.session.execute(
                select(FundNav).where(FundNav.fund_code == code)
            ).scalars()
        }
        for trade_date, unit, cumulative, adjusted, growth in rows:
            row = existing.get(trade_date)
            if row is None:
                self.session.add(
                    FundNav(
                        fund_code=code,
                        trade_date=trade_date,
                        unit_nav=unit,
                        cumulative_nav=cumulative,
                        adjusted_nav=adjusted,
                        daily_growth=growth,
                    )
                )
            else:
                row.unit_nav = unit
                row.cumulative_nav = cumulative
                row.adjusted_nav = adjusted
                row.daily_growth = growth
        self.session.flush()
        return len(rows)


class FundNavCoverageRepository:
    """``fund_nav_coverage`` 已回源窗口表。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, code: str) -> Optional[FundNavCoverage]:
        """取覆盖记录。"""
        return self.session.get(FundNavCoverage, code)

    def covers_start(self, code: str, start: datetime) -> bool:
        """判断此前是否确实向这么早的区间取过数。

        末端新鲜度由 ``FundService`` 依据实际最新净值日判断，两者互补。
        """
        record = self.get(code)
        return record is not None and record.start_date <= start

    def mark(self, code: str, start: datetime, end: datetime) -> None:
        """登记本次**请求窗口**已成功回源。

        合并规则：包含则不缩小、交叠取并集、完全不相交则替换。
        不相交时绝不合并，否则会把中间从未取过数的空档虚报为已覆盖。
        """
        record = self.get(code)
        if record is None:
            self.session.add(
                FundNavCoverage(fund_code=code, start_date=start, end_date=end)
            )
            self.session.flush()
            return

        if start >= record.start_date and end <= record.end_date:
            return

        if start <= record.end_date and end >= record.start_date:
            new_start = min(record.start_date, start)
            new_end = max(record.end_date, end)
        else:
            new_start, new_end = start, end

        record.start_date = new_start
        record.end_date = new_end
        self.session.flush()


class FundProfileRepository:
    """``fund_profiles`` 档案卡缓存表。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, code: str) -> Optional[Tuple[str, datetime]]:
        """取缓存，返回 ``(payload JSON, 更新时间)``；没有则 None。"""
        row = self.session.get(FundProfileRow, code)
        if row is None:
            return None
        return row.payload, row.updated_at

    def save(self, code: str, payload_json: str) -> None:
        """写入/覆盖档案缓存（按主键）。"""
        row = self.session.get(FundProfileRow, code)
        if row is None:
            self.session.add(FundProfileRow(fund_code=code, payload=payload_json))
        else:
            row.payload = payload_json
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        self.session.flush()


class FundSearchHistoryRepository:
    """``fund_search_histories`` 基金搜索历史。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self, client_id: str, code: str, name: str, category: str = "", keep_limit: int = 10
    ) -> None:
        """记录一次搜索（同一只基金只保留最新一条），并裁剪到最近 keep_limit 条。"""
        existing = self.session.execute(
            select(FundSearchHistory).where(
                (FundSearchHistory.client_id == client_id) & (FundSearchHistory.code == code)
            )
        ).first()
        if existing is not None:
            row = existing[0]
            row.name = name
            row.category = category
            row.searched_at = datetime.now(timezone.utc).replace(tzinfo=None)
        else:
            self.session.add(
                FundSearchHistory(
                    client_id=client_id, code=code, name=name, category=category
                )
            )
        self.session.flush()
        self._trim(client_id, keep_limit)

    def _trim(self, client_id: str, keep_limit: int) -> None:
        """只保留最近 keep_limit 条，其余删除。"""
        rows = list(
            self.session.execute(
                select(FundSearchHistory)
                .where(FundSearchHistory.client_id == client_id)
                .order_by(FundSearchHistory.searched_at.desc(), FundSearchHistory.id.desc())
            ).scalars()
        )
        for stale in rows[keep_limit:]:
            self.session.delete(stale)
        self.session.flush()

    def delete_one(self, client_id: str, code: str) -> int:
        """删除该 clientId 下指定基金的一条历史。

        Args:
            client_id: 匿名客户端 ID。
            code: 基金代码。

        Returns:
            删除行数（0 表示记录不存在）。
        """
        result = self.session.execute(
            delete(FundSearchHistory).where(
                (FundSearchHistory.client_id == client_id)
                & (FundSearchHistory.code == code)
            )
        )
        self.session.flush()
        return int(result.rowcount or 0)

    def list_recent(self, client_id: str, limit: int = 10) -> List[FundSearchHistory]:
        """取最近若干条搜索历史（倒序）。"""
        return list(
            self.session.execute(
                select(FundSearchHistory)
                .where(FundSearchHistory.client_id == client_id)
                .order_by(FundSearchHistory.searched_at.desc(), FundSearchHistory.id.desc())
                .limit(limit)
            ).scalars()
        )


class FundEventRepository:
    """``fund_events`` 基金分红 / 份额折算事件表。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    def fetch_all(self, code: str) -> List[FundEvent]:
        """取某只基金的全部事件（按日期升序）。"""
        rows = (
            self.session.execute(
                select(FundEventRow)
                .where(FundEventRow.fund_code == code)
                .order_by(FundEventRow.event_date.asc(), FundEventRow.event_type.asc())
            ).scalars().all()
        )
        return [
            FundEvent(day=r.event_date.date(), kind=r.event_type, value=Decimal(r.value))
            for r in rows
        ]

    def replace_all(self, code: str, events: Sequence[FundEvent]) -> int:
        """整段替换某只基金的事件（F10 页返回全历史，重拉后以最新为准）。

        Args:
            code: 基金代码。
            events: 事件序列。

        Returns:
            写入条数。
        """
        self.session.execute(delete(FundEventRow).where(FundEventRow.fund_code == code))
        latest = {(e.day, e.kind): e for e in events}
        for e in latest.values():
            self.session.add(
                FundEventRow(
                    fund_code=code,
                    event_date=datetime.combine(e.day, datetime.min.time()),
                    event_type=e.kind,
                    value=e.value,
                )
            )
        self.session.flush()
        return len(latest)
