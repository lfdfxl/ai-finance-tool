"""股息率与利差计算单测（纯函数，不联网）。

关键用例直接复刻平安银行 000001 的真实分红记录 —— 第一版「365 天滚动」在这里
把 2023 年报 + 2024 中报 + 2024 年报加在一起（1.327 元），导致股息率尖峰。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.domain.dividend import (
    DividendEvent,
    annual_totals,
    build_annual_dividend_series,
    build_spread_series,
    build_yield_series,
    percentile_rank,
    summarize,
)
from app.domain.models import Base, DividendEventRow, MarketCache
from app.repository.dividend_event_repo import DividendEventRepository
from app.repository.market_cache_repo import MarketCacheRepository
from app.service.dividend_service import DividendService

# 平安银行真实分红（除息日, 每股, 报告期）
PX_EVENTS = [
    DividendEvent(date(2022, 7, 22), Decimal("0.2280"), date(2021, 12, 31)),
    DividendEvent(date(2023, 6, 14), Decimal("0.2850"), date(2022, 12, 31)),
    DividendEvent(date(2024, 6, 14), Decimal("0.7190"), date(2023, 12, 31)),
    DividendEvent(date(2024, 10, 10), Decimal("0.2460"), date(2024, 6, 30)),
    DividendEvent(date(2025, 6, 12), Decimal("0.3620"), date(2024, 12, 31)),
    DividendEvent(date(2025, 10, 15), Decimal("0.2360"), date(2025, 6, 30)),
    DividendEvent(date(2026, 6, 12), Decimal("0.3600"), date(2025, 12, 31)),
    DividendEvent(date(2026, 9, 24), Decimal("0.2490"), date(2026, 6, 30)),
]


def test_annual_totals_group_by_report_year() -> None:
    totals = annual_totals(PX_EVENTS)
    assert totals[2021] == Decimal("0.2280")
    assert totals[2023] == Decimal("0.7190")
    # 2024 年度 = 中报 0.246 + 年报 0.362（这正是「一年两次分红」的正确合并方式）
    assert totals[2024] == Decimal("0.6080")
    assert totals[2025] == Decimal("0.5960")


def test_switch_only_on_annual_ex_date() -> None:
    """年度切换只发生在年报除息日，且不会把两个年度加在一起。"""
    days = [date(2024, 6, 13), date(2024, 6, 14), date(2024, 10, 10),
            date(2025, 6, 11), date(2025, 6, 12), date(2026, 6, 12)]
    series = build_annual_dividend_series(days, PX_EVENTS)
    # 2024-06-13：还没到 2023 年报除息日，最近可比年度是 2022 年度
    assert series[0] == Decimal("0.2850")
    # 2024-06-14：切到 2023 年度
    assert series[1] == Decimal("0.7190")
    # 2024-10-10 中报除息：仍用 2023 年度（2024 年度还没出年报，不能拿半年报冒充全年）
    assert series[2] == Decimal("0.7190")
    # 2025-06-11：依然是 2023 年度
    assert series[3] == Decimal("0.7190")
    # 2025-06-12：2024 年报除息，切到 2024 年度 = 0.246 + 0.362
    assert series[4] == Decimal("0.6080")
    # 2026-06-12：切到 2025 年度
    assert series[5] == Decimal("0.5960")


def test_never_double_counts_two_years() -> None:
    """回归：旧算法在 2025-06-12 会算出 1.327（两个年度相加），新算法必须是 0.608。"""
    series = build_annual_dividend_series([date(2025, 6, 12)], PX_EVENTS)
    assert series[0] == Decimal("0.6080")
    assert series[0] != Decimal("1.3270")


def test_no_dividend_is_zero_not_none() -> None:
    assert build_annual_dividend_series([date(2026, 1, 5)], []) == [Decimal("0")]


def test_before_first_annual_is_none() -> None:
    """区间起点早于第一个年报除息日 → None（拿中报冒充全年是不对的）。"""
    series = build_annual_dividend_series([date(2022, 1, 1)], PX_EVENTS)
    assert series[0] is None


def test_yield_uses_close_price() -> None:
    out = build_yield_series([date(2026, 1, 5)], [Decimal("10.00")], [Decimal("0.60")])
    assert out == [Decimal("6.0000")]


def test_yield_none_when_price_or_dividend_missing() -> None:
    assert build_yield_series([date(2026, 1, 5)], [None], [Decimal("0.5")]) == [None]
    assert build_yield_series([date(2026, 1, 5)], [Decimal("10")], [None]) == [None]


def test_spread_and_percentile() -> None:
    spread = build_spread_series(
        [Decimal("5.0"), Decimal("5.5")], [Decimal("1.5"), Decimal("1.6")]
    )
    assert spread[0] == Decimal("3.5")
    values = [Decimal(str(i)) for i in range(1, 41)]
    assert percentile_rank(values, Decimal("40")) == Decimal("100.00")
    assert percentile_rank(values[:5], Decimal("3")) is None


def test_summarize_ignores_none() -> None:
    stats = summarize([Decimal("1"), None, Decimal("3"), Decimal("2")])
    assert stats["latest"] == Decimal("2")
    assert stats["average"] == Decimal("2.0000")
    assert stats["min"] == Decimal("1") and stats["max"] == Decimal("3")


class FakeDividendProvider:
    def __init__(self) -> None:
        self.calls = 0

    def fetch_events(self, code: str, limit: int = 40) -> list[DividendEvent]:
        self.calls += 1
        return PX_EVENTS


def _dividend_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'div.db'}")
    Base.metadata.create_all(engine, tables=[DividendEventRow.__table__, MarketCache.__table__])
    return sessionmaker(bind=engine)()


def test_dividend_event_repo_upsert_keeps_history(tmp_path) -> None:
    with _dividend_session(tmp_path) as s:
        repo = DividendEventRepository(s)
        assert repo.upsert("000001", PX_EVENTS) == len(PX_EVENTS)
        s.commit()
        assert repo.load("000001") == PX_EVENTS
        assert repo.upsert("000001", PX_EVENTS) == 0, "金额没变不应重复写"

        restated = replace(PX_EVENTS[0], per_share=Decimal("0.3000"))
        assert repo.upsert("000001", [restated]) == 1
        s.commit()
        loaded = repo.load("000001")
        assert len(loaded) == len(PX_EVENTS), "追溯调整不能把历史记录删掉"
        assert loaded[0].per_share == Decimal("0.3000")


def test_dividend_events_long_term_cache_avoids_refetch(tmp_path) -> None:
    """首次回源写长期表；24 小时内再查只读表，不再打上游。"""
    provider = FakeDividendProvider()
    service = DividendService(None, provider, None)  # type: ignore[arg-type]
    with _dividend_session(tmp_path) as s:
        assert service._cached_events(s, "000001") == PX_EVENTS
        assert provider.calls == 1
        assert len(DividendEventRepository(s).load("000001")) == len(PX_EVENTS)
        assert service._cached_events(s, "000001") == PX_EVENTS
        assert provider.calls == 1, "24 小时内不应再次回源"


def test_legacy_market_cache_is_backfilled_without_refetch(tmp_path) -> None:
    """012 迁移前的 market_cache 明细自动回填长期表，不额外请求上游。"""
    provider = FakeDividendProvider()
    service = DividendService(None, provider, None)  # type: ignore[arg-type]
    with _dividend_session(tmp_path) as s:
        MarketCacheRepository(s).put("dividend:000001", [
            {"ex": e.ex_date.isoformat(), "ps": str(e.per_share), "rp": e.report_date.isoformat()}
            for e in PX_EVENTS
        ])
        s.commit()
        assert service._cached_events(s, "000001") == PX_EVENTS
        assert provider.calls == 0
        assert len(DividendEventRepository(s).load("000001")) == len(PX_EVENTS)
