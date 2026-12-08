"""量能序列（daily_ohlcv）测试（2026-11-27）。

覆盖三层：
    1. 同花顺解析：字段顺序是「开高低收」、成交量 0 归一为 None；
    2. 仓储：upsert 幂等、金额空值不覆盖已有值；
    3. 服务：首次全量拉、已覆盖零回源、拉长区间补历史、两市缺一侧留空、末点用快照补。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.datasource.market import IndexQuote, MarketDataSourceError
from app.datasource.turnover import (
    OhlcvRow,
    TurnoverDataProvider,
    TurnoverDataSourceError,
    ths_code,
)
from app.domain.models import Base
from app.repository.daily_ohlcv_repo import DailyOhlcvRepository
from app.service.market_service import MarketService, required_last_trading_day


# --------------------------------------------------------------------------- 夹具
@pytest.fixture()
def session() -> Session:
    """内存 SQLite，按 ORM 元数据建表。"""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


class FakeTurnover:
    """按 (kind, code, year) 返回预设数据的替身。"""

    name = "test:turnover"

    def __init__(self, data: Dict[Tuple[str, str, int], List[OhlcvRow]]) -> None:
        self.data = data
        self.calls: List[Tuple[str, str, Tuple[int, ...]]] = []

    def fetch_years(self, kind: str, code: str, years) -> List[OhlcvRow]:
        self.calls.append((kind, code, tuple(years)))
        rows: List[OhlcvRow] = []
        for year in years:
            rows.extend(self.data.get((kind, code, year), []))
        if not rows:
            raise TurnoverDataSourceError("替身没有数据")
        return sorted(rows, key=lambda r: r.trade_date)


class FakeQuotes:
    """只实现 fetch_quotes 的行情替身（用于末点补值）。"""

    name = "test:market"

    def __init__(self, amounts: Optional[Dict[str, str]] = None) -> None:
        self.amounts = amounts or {}

    def fetch_quotes(self, codes=None, force: bool = False):
        out = []
        for code, amount in self.amounts.items():
            out.append(
                IndexQuote(
                    code=code, name=code, price=Decimal("3600"), change=Decimal("10"),
                    change_pct=Decimal("0.3"), open=None, high=None, low=None,
                    pre_close=None, volume=Decimal("60000000"), amount=Decimal(amount),
                )
            )
        return out


def _row(day: str, amount: str = "100000000000", volume: str = "5000000000") -> OhlcvRow:
    return OhlcvRow(
        trade_date=day,
        open=Decimal("3000"),
        high=Decimal("3100"),
        low=Decimal("2990"),
        close=Decimal("3050"),
        volume=Decimal(volume),
        amount=Decimal(amount),
    )


# --------------------------------------------------------------------------- 数据源
def test_ths_code_mapping() -> None:
    assert ths_code("INDEX", "SH000001") == "hs_1A0001", "上证指数要用历史遗留代码"
    assert ths_code("INDEX", "SZ399106") == "hs_399106"
    assert ths_code("STOCK", "600519") == "hs_600519"
    assert ths_code("STOCK", "000001") == "hs_000001"


def test_parse_year_file_field_order() -> None:
    """同花顺字段是「日期,开,高,低,收,量,额」，不是开收高低。"""
    payload = (
        'quotebridge_v6_line_hs_1A0001_01_2024({'
        '"data":"20240102,2972.78,2976.27,2962.28,2962.28,30414179000,345950730000.00,0.683;'
        '20240103,2960.00,2980.00,2950.00,2975.00,31000000000,350000000000.00,0.4"'
        "})"
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=payload)))
    provider = TurnoverDataProvider(client=client)
    rows = provider.fetch_year("INDEX", "SH000001", 2024)

    assert len(rows) == 2
    first = rows[0]
    assert first.trade_date == "2024-01-02"
    assert first.open == Decimal("2972.78")
    assert first.high == Decimal("2976.27")
    assert first.low == Decimal("2962.28")
    assert first.close == Decimal("2962.28"), "第 5 列才是收盘"
    assert first.volume == Decimal("30414179000")
    assert first.amount == Decimal("345950730000.00")


def test_zero_volume_normalized_to_none() -> None:
    """当日占位行的成交量 0 不能当真实值，否则会覆盖成 0。"""
    payload = 'x({"data":"20261127,,,,3476.81,0,,0.000"})'
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=payload)))
    provider = TurnoverDataProvider(client=client)
    rows = provider.fetch_year("INDEX", "SH000001", 2026)
    assert rows[0].volume is None
    assert rows[0].amount is None


def test_missing_year_is_tolerated() -> None:
    """某一年没有文件（未上市等）不应让整段失败。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if "2023" in str(request.url):
            return httpx.Response(200, text='x({"data":"20230103,1,1,1,1,10,100,0"})')
        return httpx.Response(404, text="not found")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = TurnoverDataProvider(client=client, max_retries=0)
    rows = provider.fetch_years("STOCK", "600519", [2023, 2024])
    assert len(rows) == 1


# --------------------------------------------------------------------------- 仓储
def test_upsert_is_idempotent_and_keeps_amount(session: Session) -> None:
    repo = DailyOhlcvRepository(session)
    repo.upsert_many("INDEX", "SH000001", [_row("2026-11-26", amount="123")], "src-a")
    repo.upsert_many("INDEX", "SH000001", [_row("2026-11-26", amount="123")], "src-a")
    assert len(repo.load_range("INDEX", "SH000001", date(2026, 11, 1), date(2026, 11, 30))) == 1

    # 第二次带空成交额（腾讯源），不能把已有金额抹掉
    repo.upsert_many(
        "INDEX",
        "SH000001",
        [OhlcvRow("2026-11-26", None, None, None, Decimal("3050"), Decimal("1"), None)],
        "src-b",
    )
    rows = repo.load_range("INDEX", "SH000001", date(2026, 11, 1), date(2026, 11, 30))
    assert rows[0].amount == "123"


# --------------------------------------------------------------------------- 服务
def _recent_days(count: int = 3) -> List[str]:
    """取「最近应到交易日」及其之前若干天，升序返回。

    为什么不在用例里写死 ``2026-11-27``：服务判末端是否到齐用的是
    ``required_last_trading_day(today, now)``——收盘后这个值就是「今天」，
    写死日期意味着下一个交易日之后「已覆盖」永远不成立，用例必然开始回源。
    这里用同一判据推导，用例才跟得上日历。
    """
    latest = required_last_trading_day(date.today(), datetime.now())
    return [(latest - timedelta(days=offset)).isoformat() for offset in range(count - 1, -1, -1)]


def _two_market_data() -> Dict[Tuple[str, str, int], List[OhlcvRow]]:
    days = _recent_days()
    this_year = date.fromisoformat(days[-1]).year
    return {
        ("INDEX", "SH000001", this_year): [_row(d, amount="100000000000", volume="5000000000") for d in days],
        ("INDEX", "SZ399106", this_year): [_row(d, amount="200000000000", volume="7000000000") for d in days],
        ("STOCK", "600519", this_year): [_row(d, amount="5000000000", volume="3000000") for d in days],
    }


def test_first_load_fetches_and_sums_two_markets(session: Session) -> None:
    fake = FakeTurnover(_two_market_data())
    service = MarketService(FakeQuotes(), fake)
    data = service.turnover(session, years=1)

    assert len(data.points) == 3
    first = data.points[0]
    # 1000 亿 + 2000 亿 = 3000 亿
    assert first.amount == pytest.approx(3000.0)
    # 50 亿股 + 70 亿股 = 120 亿股 = 1.2 亿手
    assert first.volume == pytest.approx(1.2)
    assert data.meta.fromCache is False, "首次必然回源"


def _two_market_with_prev_year() -> Dict[Tuple[str, str, int], List[OhlcvRow]]:
    """包含上一年年末的数据：1 年区间跨两个自然年，起点必须真被覆盖。"""
    days = _recent_days()
    this_year = date.fromisoformat(days[-1]).year
    prev = this_year - 1
    return {
        ("INDEX", "SH000001", prev): [_row(f"{prev}-11-20", amount="100000000000", volume="5000000000")],
        ("INDEX", "SZ399106", prev): [_row(f"{prev}-11-20", amount="200000000000", volume="7000000000")],
        ("INDEX", "SH000001", this_year): [_row(d, amount="100000000000", volume="5000000000") for d in days],
        ("INDEX", "SZ399106", this_year): [_row(d, amount="200000000000", volume="7000000000") for d in days],
    }


def test_second_call_hits_cache(session: Session) -> None:
    fake = FakeTurnover(_two_market_with_prev_year())
    service = MarketService(FakeQuotes(), fake)
    service.turnover(session, years=1)
    calls_after_first = len(fake.calls)

    data = service.turnover(session, years=1)
    assert len(fake.calls) == calls_after_first, "已覆盖时不应再回源"
    assert data.meta.fromCache is True


def test_longer_range_backfills_older_years(session: Session) -> None:
    """1 年 → 2 年时，应补更早的年份，而不是整段重拉。"""
    data_map = _two_market_data()
    data_map[("INDEX", "SH000001", date.today().year - 1)] = [_row("2025-06-03")]
    data_map[("INDEX", "SZ399106", date.today().year - 1)] = [_row("2025-06-03")]

    fake = FakeTurnover(data_map)
    service = MarketService(FakeQuotes(), fake)

    service.turnover(session, years=1)
    before = len(fake.calls)
    service.turnover(session, years=2)

    new_calls = fake.calls[before:]
    assert new_calls, "拉长区间应触发回源"
    assert any(date.today().year - 2 in call[2] for call in new_calls), "应补更早的年份"


def test_one_side_missing_leaves_point_out(session: Session) -> None:
    """深市缺某天时，该天不出点（不拿沪市单边冒充两市）。"""
    this_year = date.today().year
    fake = FakeTurnover(
        {
            ("INDEX", "SH000001", this_year): [_row("2026-11-25"), _row("2026-11-26")],
            ("INDEX", "SZ399106", this_year): [_row("2026-11-25")],
        }
    )
    service = MarketService(FakeQuotes(), fake)
    data = service.turnover(session, years=1)
    assert [p.date for p in data.points] == ["2026-11-25"]


def test_last_point_filled_by_snapshot(session: Session) -> None:
    """末点成交额为空时，用当日快照补；成交量也缺则一并补。"""
    today = date.today()
    if today.weekday() >= 5:
        pytest.skip("周末没有当日快照语义")

    this_year = today.year
    fake = FakeTurnover(
        {
            ("INDEX", "SH000001", this_year): [
                OhlcvRow(today.isoformat(), None, None, None, Decimal("3600"), None, None)
            ],
            ("INDEX", "SZ399106", this_year): [
                OhlcvRow(today.isoformat(), None, None, None, Decimal("2000"), None, None)
            ],
        }
    )
    quotes = FakeQuotes({"SH000001": "929777242144.2", "SZ399001": "1070017207174.68"})
    service = MarketService(quotes, fake)
    data = service.turnover(session, years=1)

    point = data.points[-1]
    assert point.date == today.isoformat()
    assert point.amount == pytest.approx(19997.94, abs=0.01)
    assert point.volume == pytest.approx(1.2, abs=0.01)


def test_overlay_amount_attached(session: Session) -> None:
    fake = FakeTurnover(_two_market_data())
    service = MarketService(FakeQuotes(), fake)
    data = service.turnover(session, years=1, overlay_code="600519")

    assert data.overlayCode == "600519"
    assert data.points[0].overlayAmount == pytest.approx(50.0)  # 50 亿


def test_source_failure_without_cache_raises(session: Session) -> None:
    class Broken:
        name = "broken"

        def fetch_years(self, kind, code, years):
            raise TurnoverDataSourceError("upstream down")

    service = MarketService(FakeQuotes(), Broken())
    with pytest.raises(MarketDataSourceError):
        service.turnover(session, years=1)


def test_ths_code_rejects_unsafe_characters() -> None:
    """代码会被拼进上游路径，非法字符必须拒绝（纵深防御）。"""
    for bad in ("../../x", "sh000001/../..", "abc def", "a", ""):
        with pytest.raises(TurnoverDataSourceError):
            ths_code("INDEX", bad)
