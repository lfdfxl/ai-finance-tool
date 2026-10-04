"""指标区间覆盖仓储。

用途: 记录「每只股票已成功向上游取过数的**请求窗口**」，
      供 ``ChartService`` 判定缓存是否足以覆盖当前查询区间。
模块: repository.coverage_repo
作者: WorkBuddy
创建/更新时间: 2026-10-04
依赖: sqlalchemy, app.domain.models

为什么需要它（原始缺陷）:
    ``daily_metrics`` 只记录「有哪些行」，不记录「问过哪些区间」。
    原实现仅凭「最新一行是否贴近查询终点」判断缓存充分性，于是：

      首次查询 3 年 -> 落库 2023-10 起
      改查 10 年   -> 区间内已有行且末端新鲜，被判「缓存充分」-> 不回源
                   -> 图表被**静默截断**在 2023-10，用户无从察觉

    行数少不等于数据缺：也可能只是当初只问了那么长。因此必须把「请求过的窗口」
    单独记下来，才能区分「上游没有更早的数据」与「我们从来没有问过更早的数据」。

记录口径（关键，不要改成「返回数据的最早/最晚日期」）:
    ``start_date`` / ``end_date`` 记的是**请求窗口**，不是返回序列的边界。
    若记成后者，「只问了 3 年」会被永久固化成「该股最早只有 3 年数据」，
    缺陷被写进数据库且再也无法自愈。

适用口径:
    ``daily_metrics`` 的 close_price / adjusted_close 是**与请求无关**的权威口径
    （不复权 + 前复权），回源时恒以 ``CANONICAL_ADJUST`` 取数，故覆盖窗口按股票
    维度记一条即可，无需按 adjust 拆分。
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.domain.models import MetricsCoverage


class MetricsCoverageRepository:
    """``metrics_coverage`` 表数据访问对象。

    Args:
        session: ORM 会话。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, stock_id: int) -> Optional[MetricsCoverage]:
        """取某股票的覆盖记录；从未回源过时返回 None。

        Args:
            stock_id: 股票主键。

        Returns:
            ``MetricsCoverage`` 实例或 None。
        """
        return self.session.get(MetricsCoverage, stock_id)

    def covers_start(self, stock_id: int, start: datetime) -> bool:
        """判断「已取过数的窗口」是否覆盖查询起点。

        只判起点，理由：区间**末端**的新鲜度由
        ``ChartService._cache_is_fresh`` 依据实际行判断（最新交易日是否贴近
        查询终点），两者互补。若这里重复判末端，反而会在「上游最新交易日
        落后于自然日」时误判缓存失效。

        Args:
            stock_id: 股票主键。
            start: 本次查询的区间起点（含）。

        Returns:
            True 表示此前确实向该区间之前（含该点）取过数，无需回源补历史。
        """
        record = self.get(stock_id)
        return record is not None and record.start_date <= start

    def mark(self, stock_id: int, start: datetime, end: datetime) -> None:
        """登记「本次请求窗口已成功向上游取过数」。

        合并规则（务必保持保守，宁可多回源一次，也不能虚报覆盖）:

        1. 新窗口被旧窗口**完全包含** -> 保持不变。
           不缩小的理由: 前端默认 3 年，用户会反复点 10 年 / 5 年 / 10 年，
           若每次都用较窄窗口覆盖记录，每次点击都要回源一次。
        2. 新旧窗口**有交叠** -> 取并集。
           两段都确实取过数，且并集连续，故可以合并。
        3. 完全**不相交**（中间存在从未取过数的空档）-> 以新窗口为准。
           反例: [2016-2017] 与 [2023-2026] 的并集会把 2018~2022 这段从没
           问过的空档也宣称「已覆盖」，等于把静默截断重新引入 —— 这正是
           本表要修的缺陷，不能自己再制造一次。

        Args:
            stock_id: 股票主键。
            start: 本次请求窗口起点（含）。
            end: 本次请求窗口终点（含）。
        """
        record = self.get(stock_id)
        if record is None:
            self.session.add(
                MetricsCoverage(stock_id=stock_id, start_date=start, end_date=end)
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
