"""日频指标仓储。

用途: 封装 daily_metrics 表的批量幂等 upsert 与区间查询。
模块: repository.metrics_repo
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy, app.domain.models, app.datasource.base

幂等策略:
    以 (stock_id, trade_date) 为唯一键，采用「先查后写 + 差异化更新」，
    避免 SQLite 上 ON CONFLICT DO UPDATE 与 ORM 混用带来的复杂度，
    同时保证重复查询不会产生重复行。

字段级来源保护（重要）:
    真实数据与示例数据（``is_sample=True``）可能落在同一个 (股票, 日期) 上，
    因此覆盖规则必须区分来源，而不能只看「新值是否为 None」：

    1. 示例行**不得覆盖**真实行 —— 真实数据一旦落库即为权威，
       否则一次瞬时降级就会把真实行情改写成伪造值。
    2. 真实行覆盖示例行时，真实来源**未提供**的字段必须**清空**而不是保留旧值 ——
       否则伪造数值会挂上真实来源标识，此后无法从数据上分辨真假。
    3. 真实行覆盖真实行时，仍遵循「缺值不回写空」，保护已有的有效值。
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.datasource.base import MetricRow
from app.domain.models import DailyMetric, utcnow


class MetricsRepository:
    """``daily_metrics`` 表数据访问对象。

    Args:
        session: ORM 会话。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def fetch_range(
        self, stock_id: int, start: datetime, end: datetime
    ) -> Sequence[DailyMetric]:
        """查询区间内的指标行（升序）。

        Args:
            stock_id: 股票主键。
            start: 区间起（含）。
            end: 区间止（含）。

        Returns:
            DailyMetric 列表，按 trade_date 升序。
        """
        stmt = (
            select(DailyMetric)
            .where(
                DailyMetric.stock_id == stock_id,
                DailyMetric.trade_date >= start,
                DailyMetric.trade_date <= end,
            )
            .order_by(DailyMetric.trade_date.asc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def count_range(self, stock_id: int, start: datetime, end: datetime) -> int:
        """统计区间内行数。"""
        stmt = select(func.count(DailyMetric.id)).where(
            DailyMetric.stock_id == stock_id,
            DailyMetric.trade_date >= start,
            DailyMetric.trade_date <= end,
        )
        return int(self.session.execute(stmt).scalar_one())

    def latest_date(self, stock_id: int) -> Optional[datetime]:
        """区间内最新交易日。"""
        stmt = select(func.max(DailyMetric.trade_date)).where(DailyMetric.stock_id == stock_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def bulk_upsert(self, stock_id: int, rows: Sequence[MetricRow]) -> int:
        """批量幂等写入。

        按来源区分覆盖规则，详见模块 docstring 的「字段级来源保护」。

        Args:
            stock_id: 股票主键。
            rows: provider 返回的指标行。

        Returns:
            实际新增或更新的行数（被跳过的示例覆盖行不计入）。

        Example:
            >>> n = repo.bulk_upsert(stock.id, result.rows)  # doctest: +SKIP
        """
        if not rows:
            return 0

        dates = [datetime(r.trade_date.year, r.trade_date.month, r.trade_date.day) for r in rows]
        existing_rows = self.session.execute(
            select(DailyMetric).where(
                DailyMetric.stock_id == stock_id,
                DailyMetric.trade_date.in_(dates),
            )
        ).scalars().all()
        existing: Dict[datetime, DailyMetric] = {r.trade_date: r for r in existing_rows}

        affected = 0
        for row, dt in zip(rows, dates):
            current = existing.get(dt)
            if current is None:
                self.session.add(DailyMetric(
                    stock_id=stock_id,
                    trade_date=dt,
                    close_price=row.close_price,
                    adjusted_close=row.adjusted_close,
                    pe_ttm=row.pe_ttm,
                    pb_mrq=row.pb_mrq,
                    source=row.source or "unknown",
                    is_sample=row.is_sample,
                    created_at=utcnow(),
                ))
                affected += 1
                continue

            changed = False

            # 真实数据一经落库即为权威：降级示例数据不得回写覆盖，
            # 否则一次瞬时降级会把已经拿到的真实行情改写成伪造值。
            if row.is_sample and not current.is_sample:
                continue

            replacing_sample = current.is_sample and not row.is_sample
            for field in ("close_price", "adjusted_close", "pe_ttm", "pb_mrq"):
                new_val = getattr(row, field)
                if new_val is not None:
                    if getattr(current, field) != new_val:
                        setattr(current, field, new_val)
                        changed = True
                elif replacing_sample and getattr(current, field) is not None:
                    # 旧值来自示例数据，而真实来源未提供该字段
                    # （例如真实估值尚未更新到今日、港股估值接口不提供 PE/PB）。
                    # 必须清空：保留示例值等于给伪造数值盖上真实来源的标识，
                    # 之后再也无法从数据上分辨真假，是最隐蔽的错误。
                    setattr(current, field, None)
                    changed = True

            if row.source and current.source != row.source:
                current.source = row.source
                changed = True
            # is_sample 只可由 True 降为 False，且必须与上面对示例残留的清空同时发生
            if replacing_sample:
                current.is_sample = False
                changed = True
            if changed:
                affected += 1

        self.session.flush()
        return affected

    def delete_sample_range(
        self, stock_id: int, start: datetime, end: datetime
    ) -> int:
        """删除区间内的示例数据行。

        用途: 真实数据到达后调用。示例数据是降级兜底的**伪造序列**，
        一旦同一区间有了真实来源，未被真实数据覆盖的示例行必须清除，
        否则它们会以「真实点」的形态留在同一条折线上（例如真实行情只到上周五，
        而示例数据已经造出了今天的数据），使图表混入凭空的数值。

        仅删除 ``is_sample = True`` 的行，真实行不受影响。

        Args:
            stock_id: 股票主键。
            start: 区间起（含）。
            end: 区间止（含）。

        Returns:
            删除行数。
        """
        result = self.session.execute(
            delete(DailyMetric).where(
                DailyMetric.stock_id == stock_id,
                DailyMetric.trade_date >= start,
                DailyMetric.trade_date <= end,
                DailyMetric.is_sample.is_(True),
            )
        )
        self.session.flush()
        return int(result.rowcount or 0)
