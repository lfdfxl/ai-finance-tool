"""缓存新鲜度判据的单元测试。

用途: 锁定「末端必须到应到交易日」这条规则，防止退回固定天数的宽松判据。
模块: tests.unit.test_cache_freshness
作者: WorkBuddy
创建/更新时间: 2026-10-29
依赖: pytest, app.service.chart_service

背景（真实缺陷）:
    旧规则是 ``latest >= end - 10 天``。用户 2026-10-29 查询终点 10-29，
    而缓存只到 10-20（差 9 天）就被判「新鲜」，直接命中缓存 ——
    图表停更 7 个交易日却显示 fromCache，无人察觉。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Sequence

import pytest

from app.domain.models import DailyMetric
from app.service.chart_service import (
    CACHE_REVALIDATE_MINUTES,
    ChartService,
    expected_last_trading_day,
)

# 2026-10-29 是周四
THU = date(2026, 10, 29)


def _rows(*days: date) -> Sequence[DailyMetric]:
    """构造只带 trade_date 的指标行（判据只用到这个字段）。"""
    return [DailyMetric(stock_id=1, trade_date=d) for d in days]


class TestExpectedLastTradingDay:
    """应到最新交易日的估算。"""

    def test_today_is_weekday_uses_previous_day(self):
        """当日 K 线未收盘，故只要求到昨天。"""
        assert expected_last_trading_day(THU, THU) == date(2026, 10, 28)

    def test_monday_falls_back_to_friday(self):
        """周一：昨天是周日，应回退到上周五。"""
        monday = date(2026, 11, 2)
        assert expected_last_trading_day(monday, monday) == date(2026, 10, 30)

    def test_sunday_falls_back_to_friday(self):
        """周日查询：应到上周五。"""
        sunday = date(2026, 11, 1)
        assert expected_last_trading_day(sunday, sunday) == date(2026, 10, 30)

    def test_historical_end_is_not_shifted_back(self):
        """历史区间必须以 end 本身为准，不能减一天（否则会吞掉 end 当天的数据）。"""
        end = date(2026, 9, 1)   # 周二
        assert expected_last_trading_day(end, THU) == date(2026, 9, 1)

    def test_future_end_capped_by_today(self):
        """用户选未来日期时，以今天为上限。"""
        future = date(2026, 12, 31)
        assert expected_last_trading_day(future, THU) == date(2026, 10, 28)

    def test_weekend_end_in_past_falls_back_to_friday(self):
        """历史终点落在周六：应到周五。"""
        sat = date(2026, 10, 17)
        assert expected_last_trading_day(sat, THU) == date(2026, 10, 16)

    def test_weekend_end_after_today_capped_by_today(self):
        """终点在明天（周六）时，以今天为上限，再过一天即昨天。"""
        sat = date(2026, 10, 31)
        assert expected_last_trading_day(sat, THU) == date(2026, 10, 28)


class TestCacheIsFresh:
    """新鲜度判据本体。"""

    def test_stale_by_one_week_is_not_fresh(self):
        """核心回归：缓存到 10-20、查询到 10-29，必须判为不新鲜。"""
        rows = _rows(date(2026, 10, 16), date(2026, 10, 19), date(2026, 10, 20))
        assert ChartService._cache_is_fresh(rows, THU, today=THU) is False

    def test_yesterday_is_fresh(self):
        """有到昨天的数据即可直接命中（今天的数据还没产生）。"""
        rows = _rows(date(2026, 10, 27), date(2026, 10, 28))
        assert ChartService._cache_is_fresh(rows, THU, today=THU) is True

    def test_lagging_one_trading_day_is_stale(self):
        """只到前天（10-27）也属落后，需要回源。"""
        rows = _rows(date(2026, 10, 26), date(2026, 10, 27))
        assert ChartService._cache_is_fresh(rows, THU, today=THU) is False

    def test_empty_rows_not_fresh(self):
        assert ChartService._cache_is_fresh([], THU, today=THU) is False

    def test_historical_window_fresh(self):
        """历史区间：缓存到 09-01 才算到齐（end=09-01）。"""
        rows = _rows(date(2026, 8, 31), date(2026, 9, 1))
        assert ChartService._cache_is_fresh(rows, date(2026, 9, 1), today=THU) is True

    def test_historical_window_missing_end_day_is_stale(self):
        """只到 08-31、而 end=09-01（工作日）→ 必须回源，不能吞掉 09-01。"""
        rows = _rows(date(2026, 8, 28), date(2026, 8, 31))
        assert ChartService._cache_is_fresh(rows, date(2026, 9, 1), today=THU) is False

    def test_historical_window_truncated_is_stale(self):
        """历史区间同样不许静默截断：只到 08-25 必须回源。"""
        rows = _rows(date(2026, 8, 21), date(2026, 8, 25))
        assert ChartService._cache_is_fresh(rows, date(2026, 9, 1), today=THU) is False

    def test_same_end_and_upstream_lags_throttles(self):
        """同终点、且上游当时也没有更新数据 → 节流窗口内不回源（节假日场景）。"""
        rows = _rows(date(2026, 10, 20))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert ChartService._cache_is_fresh(
            rows, THU, today=THU,
            upstream_latest=date(2026, 10, 20),   # 上游也只有 10-20
            checked_end=THU,
            checked_at=now - timedelta(minutes=5),
        ) is True

    def test_changed_end_never_throttles(self):
        """用户把终点从 10-20 改成 10-29 → 窗口变了，必须重新校验。"""
        rows = _rows(date(2026, 10, 20))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert ChartService._cache_is_fresh(
            rows, THU, today=THU,
            upstream_latest=date(2026, 10, 20),
            checked_end=date(2026, 10, 20),       # 上次问的是 10-20
            checked_at=now - timedelta(minutes=5),
        ) is False

    def test_upstream_had_newer_data_never_throttles(self):
        """上游当时已经有比缓存更新的数据（说明落库出了问题）→ 必须回源。"""
        rows = _rows(date(2026, 10, 20))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert ChartService._cache_is_fresh(
            rows, THU, today=THU,
            upstream_latest=date(2026, 10, 28),   # 上游有 10-28，缓存却停 10-20
            checked_end=THU,
            checked_at=now - timedelta(minutes=5),
        ) is False

    def test_expired_throttle_does_not_suppress(self):
        """超过节流窗口后必须重新回源。"""
        rows = _rows(date(2026, 10, 20))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        assert ChartService._cache_is_fresh(
            rows, THU, today=THU,
            upstream_latest=date(2026, 10, 20),
            checked_end=THU,
            checked_at=now - timedelta(hours=2),
        ) is False

    def test_throttle_does_not_mask_fresh_data(self):
        """节流只在「末端落后」时才被考虑，正常新鲜无需任何节流参数。"""
        rows = _rows(date(2026, 10, 28))
        assert ChartService._cache_is_fresh(rows, THU, today=THU) is True


class TestThrottleBoundary:
    """节流窗口的边界值。"""

    @pytest.mark.parametrize("minutes,expected", [(0, True), (14, True), (16, False)])
    def test_boundary(self, minutes: int, expected: bool):
        """窗口内放过、窗口外回源。"""
        rows = _rows(date(2026, 10, 20))
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        got = ChartService._cache_is_fresh(
            rows, THU, today=THU,
            upstream_latest=date(2026, 10, 20),
            checked_end=THU,
            checked_at=now - timedelta(minutes=minutes),
        )
        assert got is expected, f"{minutes} 分钟前校验过，应为 {expected}"
        assert CACHE_REVALIDATE_MINUTES == 15
