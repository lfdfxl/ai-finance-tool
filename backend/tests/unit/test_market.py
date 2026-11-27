"""大盘数据模块测试（2026-11-27）。

分两层：
    1. 数据源：用 httpx.MockTransport 断言上游字段解析、多域名回退、失败抛出；
    2. 业务层：用替身 provider 断言格式化、涨跌方向、汇总口径、日线降级。

全部离线，不依赖东财接口是否可用。
"""

from __future__ import annotations

from decimal import Decimal
from typing import List, Optional

import httpx
import pytest

from app.datasource.market import (
    DailyBar,
    IndexQuote,
    IntradayPoint,
    MarketDataProvider,
    MarketDataSourceError,
)
from app.service.market_service import MarketService


# --------------------------------------------------------------------------- 替身
def _quote(
    code: str = "SH000001",
    name: str = "上证指数",
    price: str = "3606.49",
    change: str = "129.61",
    pct: str = "3.73",
    high: str = "3610.72",
    low: str = "3467.41",
    pre: str = "3476.88",
    amount: str = "929777242144.20",
) -> IndexQuote:
    return IndexQuote(
        code=code,
        name=name,
        price=Decimal(price),
        change=Decimal(change),
        change_pct=Decimal(pct),
        open=Decimal("3482.38"),
        high=Decimal(high),
        low=Decimal(low),
        pre_close=Decimal(pre),
        volume=Decimal("634626966"),
        amount=Decimal(amount),
    )


class FakeProvider:
    """替身数据源：只实现 MarketService 用到的方法。"""

    name = "test:market"

    def __init__(self, quotes=None, fail_daily: bool = False) -> None:
        self.quotes = quotes or [
            _quote(),
            _quote(
                "SZ399001", "深证成指", "10814.02", "-131.00", "-1.20",
                high="10900.00", low="10700.00", pre="10945.02",
                amount="1070017207174.68",
            ),
        ]
        self.fail_daily = fail_daily
        self.closed = False

    def fetch_quotes(self, codes=None, force: bool = False):
        return self.quotes

    def fetch_intraday(self, code: str, force: bool = False):
        return (
            "2026-11-27",
            Decimal("3476.88"),
            [
                IntradayPoint("09:30", Decimal("3482.38"), Decimal("3488.03"), Decimal("4489631"), None),
                IntradayPoint("15:00", Decimal("3606.49"), Decimal("3709.43"), Decimal("6387069"), None),
            ],
        )

    def fetch_daily(self, code: str, limit: int = 60, force: bool = False) -> List[DailyBar]:
        if self.fail_daily:
            raise MarketDataSourceError("上游未响应")
        return [
            DailyBar("2026-11-26", Decimal("3420"), Decimal("3476.88"), Decimal("3490"), Decimal("3410"), Decimal("600000000"), None),
            DailyBar("2026-11-27", Decimal("3482.38"), Decimal("3606.49"), Decimal("3610.72"), Decimal("3467.41"), Decimal("634626966"), None),
        ]

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------------------- 数据源
def _transport(kline_ok_host: Optional[str] = "2.push2his.eastmoney.com") -> httpx.MockTransport:
    """按路径分发的上游替身。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/ulist.np/get"):
            return httpx.Response(200, json={
                "rc": 0,
                "data": {
                    "total": 2,
                    "diff": [
                        {
                            "f2": 3606.49, "f3": 3.73, "f4": 129.61, "f5": 634626966,
                            "f6": 929777242144.2, "f12": "000001", "f13": 1, "f14": "上证指数",
                            "f15": 3610.72, "f16": 3467.41, "f17": 3482.38, "f18": 3476.88,
                        },
                        {
                            "f2": 10814.02, "f3": -1.2, "f4": -131.0, "f5": 761605757,
                            "f6": 1070017207174.68, "f12": "399001", "f13": 0, "f14": "深证成指",
                            "f15": 10900.0, "f16": 10700.0, "f17": 10945.0, "f18": 10945.02,
                        },
                    ],
                },
            })
        if path.endswith("/trends2/get"):
            return httpx.Response(200, json={
                "data": {
                    "name": "上证指数",
                    "preClose": 3476.88,
                    "trends": [
                        "2026-11-27 09:30,3482.38,3482.38,3482.38,3482.38,4489631,4730879744.00,3488.032",
                        "2026-11-27 15:00,3607.71,3606.49,3607.71,3606.49,6387069,7335142400.00,3709.427",
                    ],
                },
            })
        if path.endswith("/kline/get"):
            if kline_ok_host and request.url.host == kline_ok_host:
                return httpx.Response(200, json={
                    "data": {
                        "klines": [
                            "2026-11-26,3420.00,3476.88,3490.00,3410.00,600000000,850000000000.00",
                            "2026-11-27,3482.38,3606.49,3610.72,3467.41,634626966,929777242144.20",
                        ]
                    }
                })
            return httpx.Response(500, json={"error": "blocked"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _provider(kline_ok_host: Optional[str] = "2.push2his.eastmoney.com") -> MarketDataProvider:
    client = httpx.Client(transport=_transport(kline_ok_host))
    return MarketDataProvider(client=client, direct_client=client, max_retries=0)


def test_quotes_parsed_and_ordered() -> None:
    provider = _provider()
    quotes = provider.fetch_quotes(["SZ399001", "SH000001"])
    assert [q.code for q in quotes] == ["SZ399001", "SH000001"]
    first = quotes[1]
    assert first.name == "上证指数"
    assert first.price == Decimal("3606.49")
    assert first.change_pct == Decimal("3.73")
    assert first.amount == Decimal("929777242144.2")


def test_quotes_cache_hit_without_second_request() -> None:
    """20 秒内的重复取数应命中进程内缓存，不再打上游。"""
    calls = {"n": 0}
    inner = _transport()

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return inner.handle_request(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = MarketDataProvider(client=client, direct_client=client, max_retries=0)

    provider.fetch_quotes(["SH000001"])
    after_first = calls["n"]
    provider.fetch_quotes(["SH000001"])
    assert calls["n"] == after_first, "20 秒内重复请求应命中缓存"


def test_intraday_parsed_with_preclose_and_avg() -> None:
    provider = _provider()
    date, pre_close, points = provider.fetch_intraday("SH000001")
    assert date == "2026-11-27"
    assert pre_close == Decimal("3476.88")
    assert len(points) == 2
    assert points[0].time == "09:30"
    assert points[0].price == Decimal("3482.38")
    assert points[0].avg_price == Decimal("3488.032")
    assert points[-1].time == "15:00"


def test_kline_falls_back_to_working_host() -> None:
    """主域被丢、2.push2his 正常时仍应拿到日线。"""
    provider = _provider(kline_ok_host="2.push2his.eastmoney.com")
    bars = provider.fetch_daily("SH000001", 60)
    assert len(bars) == 2
    assert bars[-1].trade_date == "2026-11-27"
    assert bars[-1].close == Decimal("3606.49")


def test_kline_raises_when_all_hosts_fail() -> None:
    provider = _provider(kline_ok_host=None)
    with pytest.raises(MarketDataSourceError):
        provider.fetch_daily("SH000001", 60)


def test_unknown_index_code_rejected() -> None:
    provider = _provider()
    with pytest.raises(MarketDataSourceError):
        provider.fetch_daily("XX999999", 60)


# --------------------------------------------------------------------------- 业务层
def test_service_formats_strings_and_direction() -> None:
    service = MarketService(FakeProvider())
    data = service.overview("SH000001", 60)

    assert data.selected == "SH000001"
    up = data.indexes[0]
    assert up.price == "3606.49"
    assert up.change == "+129.61"
    assert up.changePct == "+3.73"
    assert up.direction == "up"
    # 振幅 = (3610.72 - 3467.41) / 3476.88 * 100 = 4.12
    assert up.amplitude == "4.12"
    # 929777242144.20 元 = 9297.77 亿
    assert up.amount == "9297.77"

    down = data.indexes[1]
    assert down.direction == "down"
    assert down.changePct == "-1.20"


def test_service_summary_counts_and_total() -> None:
    service = MarketService(FakeProvider())
    data = service.overview("SH000001", 60)

    assert data.summary.upCount == 1
    assert data.summary.downCount == 1
    assert data.summary.flatCount == 0
    assert data.summary.leaderCode == "SH000001"
    assert data.summary.laggardCode == "SZ399001"
    # 9297.77 + 10700.17 = 19997.94 亿
    assert data.summary.totalAmount == "19997.94"


def test_service_daily_degradation_keeps_snapshot() -> None:
    """日线拿不到时页面仍可用：bars 为空 + warnings 说明，不整体失败。"""
    service = MarketService(FakeProvider(fail_daily=True))
    data = service.overview("SH000001", 60)

    assert len(data.daily.bars) == 0
    assert len(data.meta.warnings) == 1
    assert "日线" in data.meta.warnings[0]
    assert len(data.indexes) == 2, "指数卡片不受影响"
    assert len(data.intraday.points) == 2, "分时不受影响"


def test_service_clamps_days_and_unknown_code() -> None:
    service = MarketService(FakeProvider())
    data = service.overview("NOT_EXIST", 1)
    assert data.selected == "SH000001", "未知代码回落到默认指数"
    assert data.daily.days == 20, "day 参数夹到下限 20"
