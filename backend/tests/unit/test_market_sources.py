"""大盘多源负载均衡与自动切换测试（2026-12-24）。

覆盖：
    1. 腾讯 / 新浪的快照、分时、日/周/月 K 线解析；
    2. 轮询分摊、单源失败自动切换、失败冷却与 429 长冷却；
    3. 全部上游失败时的陈旧缓存兜底；
    4. MarketService.kline 与 /api/v1/market/kline 契约。
"""

from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional

import httpx
import pytest

from app.datasource.market import INDEXES, MarketDataProvider, MarketDataSourceError
from app.datasource.market_sources import MarketSourcePool
from app.service.market_service import MarketService

_TX_QUOTE = (
    'v_sh000001="'
    + "~".join(
        ["1", "上证指数", "000001", "3573.11", "3578.63", "3578.35", "118051002"]
        + ["0"] * 22 + [""]
        + [
            "20261224100021", "-5.52", "-0.15", "3579.78", "3570.20",
            "3573.11/118051002/156553824844", "118051002", "15655382", "0.24", "16.27",
        ]
    )
    + '";\n'
    + 'v_bj899050="'
    + "~".join(
        ["62", "北证50", "899050", "789.86", "781.82", "784.57", "1366241"]
        + ["0"] * 22
        + [
            "20261224100021", "8.04", "1.03", "791.95", "782.54",
            "789.86/1366241/2163355700", "1366241", "216335.57", "0.24", "16.27",
        ]
    )
    + '";\n'
)
# qt 数组里下标 4 是昨收
_tx_qt = ["1", "上证指数", "000001", "3573.11", "3578.63"] + ["0"] * 40
_TX_MINUTE = json.dumps({
    "code": 0,
    "data": {
        "sh000001": {
            "data": {
                "date": "20261224",
                "data": [
                    "0930 3578.35 3262836 3170146288.10",
                    "0931 3577.31 4622836 4490146288.10",
                ],
            },
            "qt": {"sh000001": _tx_qt},
        }
    },
})
_TX_KLINE = json.dumps({
    "code": 0,
    "data": {
        "sh000001": {
            "day": [["2026-12-23", "3592.74", "3578.63", "3606.91", "3568.37", "395535632"]],
            "week": [["2026-12-18", "3613.73", "3578.63", "3635.61", "3568.37", "1350768275"]],
            "month": [["2026-11-28", "3644.20", "3578.63", "3685.62", "3568.37", "7930484342"]],
        }
    },
})

_SINA_QUOTE = (
    'var hq_str_sh000001="上证指数,3578.3488,3578.6268,3573.3053,3579.7766,3570.1966,'
    + ",".join(["0"] * 2)
    + ",120337289,159627869775,"
    + ",".join(["0"] * 20)
    + '2026-12-24,10:01:23,00,";\n'
    + 'var hq_str_bj899050="北证50,784.571,781.823,789.338,791.954,782.540,'
    + ",".join(["0"] * 2)
    + ",137121798,2172825372,"
    + ",".join(["0"] * 20)
    + '2026-12-24,10:01:19,00";\n'
)
_SINA_ROWS = [
    {"day": "2026-12-23 14:59:00", "open": "3580", "high": "3581", "low": "3579", "close": "3580", "volume": "100000000", "amount": "1000000000"},
    {"day": "2026-12-24 09:31:00", "open": "3578", "high": "3579", "low": "3577", "close": "3578", "volume": "200000000", "amount": "2000000000"},
    {"day": "2026-12-24 09:32:00", "open": "3577", "high": "3580", "low": "3576", "close": "3579", "volume": "300000000", "amount": "3000000000"},
]


def _transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


def _provider(handler, **kwargs) -> MarketDataProvider:
    client = httpx.Client(transport=_transport(handler), timeout=5)
    return MarketDataProvider(client=client, direct_client=client, **kwargs)


def _vendor_handler(vendor: str, fail: bool = False, rate_limit: bool = False):
    """只放行指定厂商的 MockTransport。"""

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        is_tencent = "gtimg.cn" in host
        is_sina = "sinajs.cn" in host or "sina.cn" in host
        name = "tencent" if is_tencent else "sina" if is_sina else "eastmoney"
        if name != vendor or fail:
            return httpx.Response(429 if (name == vendor and rate_limit) else 500)
        if vendor == "tencent":
            if "qt.gtimg.cn" in host:
                return httpx.Response(200, content=_TX_QUOTE.encode("gbk"))
            if "minute/query" in request.url.path:
                return httpx.Response(200, json=json.loads(_TX_MINUTE))
            return httpx.Response(200, json=json.loads(_TX_KLINE))
        if "hq.sinajs.cn" in host:
            return httpx.Response(200, content=_SINA_QUOTE.encode("gbk"))
        rows = _SINA_ROWS if request.url.params.get("scale") == "1" else [
            {"day": "2026-12-22", "open": "3550", "high": "3570", "low": "3540", "close": "3560", "volume": "10000000000"},
            {"day": "2026-12-23", "open": "3560", "high": "3580", "low": "3550", "close": "3570", "volume": "20000000000"},
            {"day": "2026-12-24", "open": "3570", "high": "3590", "low": "3560", "close": "3580", "volume": "30000000000"},
        ]
        body = "/*<script>location.href='//sina.com';*/\nvar _data=(" + json.dumps(rows) + ");"
        return httpx.Response(200, content=body.encode("utf-8"))

    return handler


# --------------------------------------------------------------------------- 厂商解析
def test_tencent_parses_all_indexes_intraday_and_kline() -> None:
    p = _provider(_vendor_handler("tencent"))
    src = p.pool.sources["tencent"]
    quotes = src.fetch_quotes(["SH000001", "BJ899050"], INDEXES)
    assert len(quotes) == 2
    sh = [q for q in quotes if q.code == "SH000001"][0]
    assert sh.price == Decimal("3573.11")
    assert sh.pre_close == Decimal("3578.63")
    assert sh.amount == Decimal("156553820000")
    bj = [q for q in quotes if q.code == "BJ899050"][0]
    assert bj.price == Decimal("789.86")

    day, pre_close, points = src.fetch_intraday("SH000001", INDEXES["SH000001"])
    assert day == "2026-12-24"
    assert pre_close == Decimal("3578.63")
    assert [pt.time for pt in points] == ["09:30", "09:31"]
    assert points[1].volume == Decimal("1360000")
    assert points[1].avg_price is None, "腾讯不提供均价线，不得臆造"

    for period in ("day", "week", "month"):
        bars = src.fetch_bars("SH000001", INDEXES["SH000001"], period, 5)
        assert len(bars) == 1
        assert bars[0].close == Decimal("3578.63")
    p.close()


def test_sina_parses_quotes_filters_intraday_date_and_aggregates_week_month() -> None:
    p = _provider(_vendor_handler("sina"))
    src = p.pool.sources["sina"]
    quotes = src.fetch_quotes(["SH000001", "BJ899050"], INDEXES)
    assert len(quotes) == 2
    assert quotes[0].price == Decimal("3573.3053")
    assert quotes[0].pre_close == Decimal("3578.6268")
    assert quotes[0].change_pct < 0
    assert quotes[1].code == "BJ899050"

    day, _, points = src.fetch_intraday("SH000001", INDEXES["SH000001"])
    assert day == "2026-12-24"
    assert [pt.time for pt in points] == ["09:31", "09:32"], "跨日分时只保留最新交易日"
    assert points[0].volume == Decimal("2000000"), "股换算成手"

    daily = src.fetch_bars("SH000001", INDEXES["SH000001"], "day", 3)
    assert len(daily) == 3
    week = src.fetch_bars("SH000001", INDEXES["SH000001"], "week", 3)
    month = src.fetch_bars("SH000001", INDEXES["SH000001"], "month", 3)
    assert len(week) == 1 and week[0].close == Decimal("3580")
    assert len(month) == 1 and month[0].high == Decimal("3590")
    assert week[0].volume == Decimal("600000000"), "周量 = 日量之和（手）"
    p.close()


# --------------------------------------------------------------------------- 负载均衡与切换
def test_pool_round_robin_spreads_requests() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "qt.gtimg.cn" in request.url.host:
            return httpx.Response(200, content=_TX_QUOTE.encode("gbk"))
        if "hq.sinajs.cn" in request.url.host:
            return httpx.Response(200, content=_SINA_QUOTE.encode("gbk"))
        return httpx.Response(200, json={
            "data": {"diff": [{"f12": "000001", "f13": 1, "f14": "上证指数", "f2": 3573.11}]}
        })

    p = _provider(handler)
    p.pool._cursor = 0
    order: List[str] = []
    for _ in range(3):
        vendor, _ = p.pool.call("快照", lambda v: p.pool.sources[v].fetch_quotes(["SH000001"], INDEXES))
        order.append(vendor)
    assert order == ["eastmoney", "tencent", "sina"], "连续请求应轮询不同厂商，避免单源被封"
    p.close()


def test_pool_fails_over_and_sets_cooldown() -> None:
    """主源报错后自动切到可用源，并给坏源设置冷却。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if "qt.gtimg.cn" in request.url.host:
            return httpx.Response(200, content=_TX_QUOTE.encode("gbk"))
        return httpx.Response(500)

    p = _provider(handler)
    p.pool._cursor = 0  # 从 eastmoney 开始，必然失败
    vendor, quotes = p.pool.call("快照", lambda v: p.pool.sources[v].fetch_quotes(["SH000001", "BJ899050"], INDEXES))
    assert vendor == "tencent"
    assert len(quotes) == 2
    assert p.pool.status()["eastmoney"]["down"] is True
    assert p.pool.status()["eastmoney"]["cooldownSeconds"] > 0
    assert any("自动切换至 tencent" in w for w in p.pool.drain_warnings())
    p.close()


def test_pool_rate_limit_gets_longer_cooldown() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "qt.gtimg.cn" in request.url.host:
            return httpx.Response(200, content=_TX_QUOTE.encode("gbk"))
        return httpx.Response(429)

    p = _provider(handler)
    p.pool._cursor = 0
    p.pool.call("快照", lambda v: p.pool.sources[v].fetch_quotes(["SH000001"], INDEXES))
    assert p.pool.status()["eastmoney"]["cooldownSeconds"] >= 550
    p.close()


def test_provider_serves_stale_cache_when_all_vendors_fail() -> None:
    """全部上游封禁时展示近期缓存并告警，而不是直接 503。"""
    state = {"ok": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if not state["ok"]:
            return httpx.Response(500)
        if "qt.gtimg.cn" in request.url.host:
            return httpx.Response(200, content=_TX_QUOTE.encode("gbk"))
        return httpx.Response(500)

    p = _provider(handler)
    p.pool._cursor = 1
    first = p.fetch_quotes(["SH000001"])
    assert first[0].price == Decimal("3573.11")
    p.drain_warnings()

    state["ok"] = False
    p._quote_cache = (p._quote_cache[0] - 60, p._quote_cache[1])
    second = p.fetch_quotes(["SH000001"])
    assert second[0].price == Decimal("3573.11")
    assert any("缓存数据" in w for w in p.drain_warnings())
    p.close()


def test_provider_raises_when_all_vendors_fail_without_cache() -> None:
    p = _provider(_vendor_handler("tencent", fail=True))
    with pytest.raises(MarketDataSourceError, match="所有数据源均不可用"):
        p.fetch_quotes(["SH000001"])
    p.close()


# --------------------------------------------------------------------------- 服务与接口
def test_service_kline_uses_period_and_reports_source() -> None:
    p = _provider(_vendor_handler("tencent"))
    p.pool._cursor = 1
    svc = MarketService(p)
    data = svc.kline("SH000001", "week", 20)
    assert data.period == "week"
    assert data.meta.source == "tencent"
    assert data.bars[0].date == "2026-12-18"
    assert data.bars[0].close == 3578.63
    p.close()


def test_kline_api_validates_params(client) -> None:
    bad_code = client.get("/api/v1/market/kline?code=BADCODE")
    assert bad_code.status_code == 400
    bad_period = client.get("/api/v1/market/kline?period=year")
    assert bad_period.status_code == 400


# --------------------------------------------------------------------------- 自定义时间段
def _em_range_handler(request: httpx.Request) -> httpx.Response:
    """东财 K 线多日 fixture，用于断言区间过滤与参数透传。"""
    if "push2his" not in request.url.host:
        return httpx.Response(500)
    rows = [
        "2026-12-20,3550,3560,3570,3540,100,1000",
        "2026-12-21,3560,3570,3580,3550,110,1100",
        "2026-12-22,3570,3580,3590,3560,120,1200",
        "2026-12-23,3580,3590,3600,3570,130,1300",
        "2026-12-24,3590,3600,3610,3580,140,1400",
    ]
    return httpx.Response(200, json={"data": {"klines": rows}})


def test_kline_custom_range_filters_dates_and_reports_bounds() -> None:
    seen: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _em_range_handler(request)

    p = _provider(handler)
    p.pool._cursor = 0
    svc = MarketService(p)
    data = svc.kline("SH000001", "day", 60, start="2026-12-21", end="2026-12-23")
    assert data.start == "2026-12-21"
    assert data.end == "2026-12-23"
    assert [b.date for b in data.bars] == ["2026-12-21", "2026-12-22", "2026-12-23"]
    assert data.rangeFrom == "2026-12-21"
    assert data.rangeTo == "2026-12-23"
    # 东财必须收到 beg/end（YYYYMMDD），而不是写死 20500101
    kline_req = [r for r in seen if "/kline/get" in r.url.path][0]
    assert kline_req.url.params.get("beg") == "20261221"
    assert kline_req.url.params.get("end") == "20261223"
    p.close()


def test_kline_custom_range_empty_returns_warning() -> None:
    p = _provider(_em_range_handler)
    p.pool._cursor = 0
    svc = MarketService(p)
    data = svc.kline("SH000001", "week", 60, start="2020-01-01", end="2020-01-31")
    assert data.bars == []
    assert data.rangeFrom is None
    assert any("没有可用的 K 线数据" in w for w in data.meta.warnings)
    p.close()


def test_tencent_range_segments_cover_whole_span() -> None:
    from app.datasource.market_sources import _TencentSource

    segs = _TencentSource._range_segments("2015-01-01", "2025-12-31")
    assert segs[0][0] == "2015-01-01"
    assert segs[-1][1] == "2025-12-31"
    for start, end in segs:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        assert s <= e
        assert e.year <= s.year + 2
        assert (e - s).days <= 1095
    for i in range(1, len(segs)):
        assert date.fromisoformat(segs[i][0]) == date.fromisoformat(segs[i - 1][1]) + timedelta(days=1)


def test_sina_range_depth_guard_triggers_vendor_switch() -> None:
    p = _provider(_vendor_handler("sina"))
    p.pool._cursor = 2
    svc = MarketService(p)
    # 新浪只有最近 3 天数据，请求 2020 年起应抛错并触发切到东财/腾讯（此处仅一家故失败）
    with pytest.raises(MarketDataSourceError, match="深度不足"):
        svc.kline("SH000001", "day", 60, start="2020-01-01", end="2026-12-24")
    p.close()


def test_kline_api_validates_custom_range_params(client) -> None:
    for qs in [
        "start=2026-13-01",
        "start=20261224",
        "start=2026-12-24&end=2026-12-01",
        "end=not-a-date",
    ]:
        resp = client.get("/api/v1/market/kline?" + qs)
        assert resp.status_code == 400, qs


# --------------------------------------------------------------------------- 竞态与边界回归
def test_request_scope_isolates_warnings_and_sources() -> None:
    """不同请求线程不得共享 meta.source / meta.warnings。"""
    p = _provider(_vendor_handler("tencent"))
    p.warnings.append("A 请求降级")
    p.last_sources["quotes"] = "tencent"
    seen: Dict[str, Any] = {}

    def other_request() -> None:
        seen["warnings"] = list(p.warnings)
        seen["sources"] = dict(p.last_sources)

    t = threading.Thread(target=other_request)
    t.start()
    t.join()
    assert seen["warnings"] == []
    assert seen["sources"] == {}
    assert p.drain_warnings() == ["A 请求降级"]
    assert p.last_sources["quotes"] == "tencent"
    p.close()


def test_kline_cache_hit_keeps_cached_vendor() -> None:
    """命中 K 线缓存时 meta.source 必须如实指向缓存数据的原厂商。"""
    state = {"ok": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if not state["ok"]:
            return httpx.Response(500)
        return _em_range_handler(request)

    p = _provider(handler)
    p.pool._cursor = 0
    svc = MarketService(p)
    first = svc.kline("SH000001", "day", 60, start="2026-12-21", end="2026-12-23")
    assert first.meta.source == "eastmoney"

    state["ok"] = False
    second = svc.kline("SH000001", "day", 60, start="2026-12-21", end="2026-12-23")
    assert second.meta.source == "eastmoney"
    assert [b.date for b in second.bars] == [b.date for b in first.bars]
    p.close()


def test_sina_only_end_in_past_raises_depth_error() -> None:
    """只传过去某 end 时新浪不得静默返空，须抛错触发切源。"""
    p = _provider(_vendor_handler("sina"))
    src = p.pool.sources["sina"]
    with pytest.raises(MarketDataSourceError, match="深度不足"):
        src.fetch_bars("SH000001", INDEXES["SH000001"], "day", 6000, start=None, end="2020-03-31")
    p.close()


def test_tencent_only_end_uses_single_segment() -> None:
    from app.datasource.market_sources import _TencentSource

    segs = _TencentSource._range_segments(None, "2020-03-31")
    assert len(segs) == 1
    assert segs[0][1] == "2020-03-31"
    assert segs[0][0] <= "2018-01-01"


def test_tencent_empty_segment_raises_instead_of_silent_gap() -> None:
    """分段返回空必须报错切源，不能让整段历史静默消失。"""
    def handler(request: httpx.Request) -> httpx.Response:
        param = request.url.params.get("param", "")
        if "2005" in param or "2008" in param:
            return httpx.Response(200, json={"data": {"sh000001": {"day": []}}})
        return httpx.Response(200, json=json.loads(_TX_KLINE))

    p = _provider(handler)
    src = p.pool.sources["tencent"]
    with pytest.raises(MarketDataSourceError, match="分段返回为空"):
        src.fetch_bars("SH000001", INDEXES["SH000001"], "day", 6000, start="2005-01-01", end="2026-12-24")
    p.close()


def test_kline_shortfall_warning_distinguishes_non_trading_day() -> None:
    """接近起始日提示非交易日；差距超过一周应提示上游深度边界。"""
    p = _provider(_em_range_handler)
    p.pool._cursor = 0
    svc = MarketService(p)

    non_trading = svc.kline("SH000001", "day", 60, start="2026-12-19", end="2026-12-24")
    assert any("非交易日" in w for w in non_trading.meta.warnings)

    shortfall = svc.kline("SH000001", "day", 60, start="2026-12-01", end="2026-12-24")
    assert any("上游历史最早可追溯至 2026-12-20" in w for w in shortfall.meta.warnings)
    assert not any("非交易日" in w for w in shortfall.meta.warnings)
    assert shortfall.limit >= len(shortfall.bars)
    p.close()


# --------------------------------------------------------------------------- 竞态与边界回归
def test_request_scope_isolates_warnings_and_sources() -> None:
    """不同请求线程不得共享 meta.source / meta.warnings。"""
    p = _provider(_vendor_handler("tencent"))
    p.warnings.append("A 请求降级")
    p.last_sources["quotes"] = "tencent"
    seen: Dict[str, Any] = {}

    def other_request() -> None:
        seen["warnings"] = list(p.warnings)
        seen["sources"] = dict(p.last_sources)

    t = threading.Thread(target=other_request)
    t.start()
    t.join()
    assert seen["warnings"] == []
    assert seen["sources"] == {}
    assert p.drain_warnings() == ["A 请求降级"]
    assert p.last_sources["quotes"] == "tencent"
    p.close()


def test_kline_cache_hit_keeps_cached_vendor() -> None:
    """命中 K 线缓存时 meta.source 必须如实指向缓存数据的原厂商。"""
    state = {"ok": True}

    def handler(request: httpx.Request) -> httpx.Response:
        if not state["ok"]:
            return httpx.Response(500)
        return _em_range_handler(request)

    p = _provider(handler)
    p.pool._cursor = 0
    svc = MarketService(p)
    first = svc.kline("SH000001", "day", 60, start="2026-12-21", end="2026-12-23")
    assert first.meta.source == "eastmoney"

    state["ok"] = False
    second = svc.kline("SH000001", "day", 60, start="2026-12-21", end="2026-12-23")
    assert second.meta.source == "eastmoney"
    assert [b.date for b in second.bars] == [b.date for b in first.bars]
    p.close()


def test_sina_only_end_in_past_raises_depth_error() -> None:
    """只传过去某 end 时新浪不得静默返空，须抛错触发切源。"""
    p = _provider(_vendor_handler("sina"))
    src = p.pool.sources["sina"]
    with pytest.raises(MarketDataSourceError, match="深度不足"):
        src.fetch_bars("SH000001", INDEXES["SH000001"], "day", 6000, start=None, end="2020-03-31")
    p.close()


def test_tencent_only_end_uses_single_segment() -> None:
    from app.datasource.market_sources import _TencentSource

    segs = _TencentSource._range_segments(None, "2020-03-31")
    assert len(segs) == 1
    assert segs[0][1] == "2020-03-31"
    assert segs[0][0] <= "2018-01-01"


def test_tencent_empty_segment_raises_instead_of_silent_gap() -> None:
    """分段返回空必须报错切源，不能让整段历史静默消失。"""
    def handler(request: httpx.Request) -> httpx.Response:
        param = request.url.params.get("param", "")
        if "2005" in param or "2008" in param:
            return httpx.Response(200, json={"data": {"sh000001": {"day": []}}})
        return httpx.Response(200, json=json.loads(_TX_KLINE))

    p = _provider(handler)
    src = p.pool.sources["tencent"]
    with pytest.raises(MarketDataSourceError, match="分段返回为空"):
        src.fetch_bars("SH000001", INDEXES["SH000001"], "day", 6000, start="2005-01-01", end="2026-12-24")
    p.close()


def test_kline_shortfall_warning_distinguishes_non_trading_day() -> None:
    """接近起始日提示非交易日；差距超过一周应提示上游深度边界。"""
    p = _provider(_em_range_handler)
    p.pool._cursor = 0
    svc = MarketService(p)

    non_trading = svc.kline("SH000001", "day", 60, start="2026-12-19", end="2026-12-24")
    assert any("非交易日" in w for w in non_trading.meta.warnings)

    shortfall = svc.kline("SH000001", "day", 60, start="2026-12-01", end="2026-12-24")
    assert any("上游历史最早可追溯至 2026-12-20" in w for w in shortfall.meta.warnings)
    assert not any("非交易日" in w for w in shortfall.meta.warnings)
    assert shortfall.limit >= len(shortfall.bars)
    p.close()
