"""天天基金数据源解析单测（离线，MockTransport 不发真实请求）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import httpx
import pytest

from app.datasource.fund import (
    FundDataSourceError,
    FundDataProvider,
    _nav_date,
    _parse_fhsp_html,
    fuzzy_match_score,
    parse_js_var,
    tokenize,
)
from app.domain.fund_event import EVENT_DIVIDEND, EVENT_SPLIT


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), timeout=5)


class TestParseJsVar:
    """JS 变量解析必须用 JSON 语法边界，不能被字符串里的分号截断。"""

    def test_parses_array(self) -> None:
        text = 'var r = [["000001","HXCZ","华夏成长","混合型","HUAXIACHENGZHANG"]];'
        assert parse_js_var(text, "r") == [
            ["000001", "HXCZ", "华夏成长", "混合型", "HUAXIACHENGZHANG"]
        ]

    def test_parses_string_with_semicolon(self) -> None:
        """基金名称里含分号时，非贪婪正则会截错；这里必须完整取回。"""
        text = 'var fS_name = "测试基金;A份额"; var other = 1;'
        assert parse_js_var(text, "fS_name") == "测试基金;A份额"

    def test_missing_var_returns_none(self) -> None:
        assert parse_js_var("var a = 1;", "not_there") is None

    def test_broken_json_raises(self) -> None:
        with pytest.raises(FundDataSourceError):
            parse_js_var("var r = [{oops}];", "r")


class TestNavDate:
    """净值时间戳是北京当日 00:00 按 UTC 存，必须 +8h 才是正确日期。"""

    def test_known_timestamp(self) -> None:
        # 实测：1793894400000 对应 lsjz 的 FSRQ=2026-11-06，
        # 直接按 UTC 取会得到 2026-11-05，整体错一天。
        assert _nav_date(1793894400000) == datetime(2026, 11, 6)

    def test_inception_timestamp(self) -> None:
        assert _nav_date(1282233600000) == datetime(2010, 8, 20)


class TestCatalog:
    def _handler(self, request: httpx.Request) -> httpx.Response:
        body = (
            '\ufeffvar r = ['
            '["000001","HXCZHH","华夏成长混合","混合型-灵活","HUAXIACHENGZHANGHUNHE"],'
            '["110022","YFDXFHYGP","易方达消费行业股票","股票型","YIFANGDAXIAOFEI"],'
            '["bad","X","非法代码","债券型","X"]'
            '];'
        )
        return httpx.Response(200, text=body)

    def test_catalog_filters_bad_codes(self) -> None:
        p = FundDataProvider(client=_client(self._handler))
        try:
            entries = p.fetch_catalog()
            assert [e.code for e in entries] == ["000001", "110022"]
            assert entries[1].name == "易方达消费行业股票"
            assert entries[1].category == "股票型"
        finally:
            p.close()

    def test_search_by_code_pinyin_and_name(self) -> None:
        p = FundDataProvider(client=_client(self._handler))
        try:
            assert [e.code for e in p.search("1100", 5)] == ["110022"]
            assert [e.code for e in p.search("华夏", 5)] == ["000001"]
            assert [e.code for e in p.search("YFDXF", 5)] == ["110022"]
            assert p.search("", 5) == []
        finally:
            p.close()

    def test_catalog_is_cached(self) -> None:
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return self._handler(request)

        p = FundDataProvider(client=_client(handler))
        try:
            p.fetch_catalog()
            p.fetch_catalog()
            assert calls["n"] == 1, "TTL 内不应重复下载 2.4MB 清单"
        finally:
            p.close()

    def test_empty_catalog_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="var r = [];")

        p = FundDataProvider(client=_client(handler))
        try:
            with pytest.raises(FundDataSourceError):
                p.fetch_catalog()
        finally:
            p.close()


class TestNavHistory:
    def _handler(self, request: httpx.Request) -> httpx.Response:
        # 两天：首日 1.0000，次日 +10%（日增长率 10.00）
        body = (
            'var fS_name = "测试基金";'
            "var SYType = \"\";"
            'var Data_netWorthTrend = ['
            '{"x":1600000000000,"y":1.0,"equityReturn":0,"unitMoney":""},'
            '{"x":1600086400000,"y":1.1,"equityReturn":10.0,"unitMoney":""}'
            "];"
            "var Data_ACWorthTrend = [[1600000000000,1.0],[1600086400000,1.1]];"
        )
        return httpx.Response(200, text=body)

    def test_full_history_three_nav_types(self) -> None:
        p = FundDataProvider(client=_client(self._handler))
        try:
            history = p.fetch_nav_history("110022")
            assert history.name == "测试基金"
            assert len(history.rows) == 2
            first, second = history.rows
            assert first[1] == Decimal("1.0000")
            assert first[2] == Decimal("1.0000")
            assert first[3] == Decimal("1.0000"), "复权净值首日应以单位净值为基准"
            assert second[1] == Decimal("1.1000")
            assert second[2] == Decimal("1.1000")
            assert second[3] == Decimal("1.1000"), "日增长率 +10% 连乘应还原复权净值"
            assert second[4] == Decimal("10.0000")
        finally:
            p.close()

    def test_money_market_fund_has_no_nav_curve(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text='var fS_name = "货币A"; var SYType = "每万份收益";')

        p = FundDataProvider(client=_client(handler))
        try:
            history = p.fetch_nav_history("110006")
            assert history.rows == []
            assert any("每万份" in w for w in history.warnings)
        finally:
            p.close()

    def test_invalid_code_rejected(self) -> None:
        p = FundDataProvider(client=_client(self._handler))
        try:
            with pytest.raises(FundDataSourceError):
                p.fetch_nav_history("ABC")
        finally:
            p.close()

    def test_missing_cumulative_falls_back_with_warning(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text='var fS_name = "新基金"; var Data_netWorthTrend = '
                '[{"x":1600000000000,"y":1.0,"equityReturn":0,"unitMoney":""}];',
            )

        p = FundDataProvider(client=_client(handler))
        try:
            history = p.fetch_nav_history("000001")
            assert len(history.rows) == 1
            assert history.rows[0][2] == Decimal("1.0000")
            assert any("累计净值" in w for w in history.warnings)
        finally:
            p.close()


class TestFuzzySearch:
    """基金不像股票有明确简称，用户常按主题词/分类词/多个词搜索。"""

    # 注意顺序是 fuzzy_match_score 的签名 (code, name, pinyin, pinyin_full, category)，
    # 与 FundCatalogEntry 的字段顺序不同，别混用同一个元组。
    ARGS = ("161725", "招商中证白酒指数(LOF)A", "ZZBZ", "ZHAOSHANGZHONGZHENGBAIJIU", "指数型-股票")

    def test_tokenize_splits_common_separators(self) -> None:
        assert tokenize("白酒 指数") == ["白酒", "指数"]
        assert tokenize("白酒,指数、ETF") == ["白酒", "指数", "ETF"]
        assert tokenize("  110022  ") == ["110022"]

    def test_exact_code_scores_highest(self) -> None:
        assert fuzzy_match_score(*self.ARGS, ["161725"])[1] == "code"

    def test_multi_tokens_are_and(self) -> None:
        # 「白酒」「指数」都在名称/分类里 -> 命中；再加一个不存在的词 -> 不命中
        assert fuzzy_match_score(*self.ARGS, ["白酒", "指数"]) is not None
        assert fuzzy_match_score(*self.ARGS, ["白酒", "半导体"]) is None

    def test_category_word_matches(self) -> None:
        score = fuzzy_match_score(*self.ARGS, ["指数型"])
        assert score is not None and score[1] == "category"

    def test_pinyin_matches(self) -> None:
        score = fuzzy_match_score(*self.ARGS, ["ZZBZ"])
        assert score is not None and score[1] == "pinyin"

    def test_chinese_subsequence_is_fuzzy(self) -> None:
        # 「招白指」三个字在名称里非连续出现，仍应作为最低优先级命中
        score = fuzzy_match_score(*self.ARGS, ["招白指"])
        assert score is not None and score[1] == "fuzzy"
        assert score[0] < 300, "模糊命中必须排在精确命中之后"

    def test_single_char_subsequence_not_enabled(self) -> None:
        assert fuzzy_match_score(*self.ARGS, ["白"]) is not None, "单字仍走普通包含匹配"
        assert fuzzy_match_score(*self.ARGS, ["中证白酒X"]) is None

    def test_detail_returns_total_and_sorts_by_relevance(self) -> None:
        body = (
            'var r = ['
            '["000593","YFDXFBCP","易方达标普消费品指数美元现汇A","指数型-股票","YFD"],'
            '["009265","YFDXFJX","易方达消费精选股票","股票型","YFDXFXFJXGP"],'
            '["110022","YFDXFHYGP","易方达消费行业股票","股票型","YFDXFHYGP"]'
            "];"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=body)

        p = FundDataProvider(client=_client(handler))
        try:
            items, total = p.search_detail("易方达 消费", 10)
            assert total == 3
            assert [e.code for e in items][0] == "009265", "同分时短名称应优先"
        finally:
            p.close()

    def test_wide_word_reports_total_beyond_limit(self) -> None:
        body = 'var r = [["000001","A","新能源A","指数型-股票","A"],' \
               '["000002","B","新能源B","指数型-股票","B"],' \
               '["000003","C","新能源C","指数型-股票","C"]];'

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=body)

        p = FundDataProvider(client=_client(handler))
        try:
            items, total = p.search_detail("新能源", 2)
            assert len(items) == 2 and total == 3
        finally:
            p.close()

_DIV_HTML = """
<table>
<tr><th>年份</th><th>权益登记日</th><th>除息日</th><th>每10份分红</th><th>分红发放日</th></tr>
<tr><td>2007年</td><td>2007-01-11</td><td>2007-01-12</td><td>每10份派现金8.3100元</td><td>2007-01-17</td></tr>
<tr><td>2025年</td><td>2025-09-22</td><td>2025-09-22</td><td>每10份派现金0.1000元</td><td>2025-09-23</td></tr>
</table>
<table>
<tr><th>年份</th><th>拆分折算日</th><th>拆分类型</th><th>拆分折算比例</th></tr>
<tr><td>2021年</td><td>2021-10-22</td><td>份额分拆</td><td>1:2.0000</td></tr>
</table>
"""

_EMPTY_HTML = """
<table>
<tr><th>年份</th><th>权益登记日</th><th>除息日</th><th>每10份分红</th><th>分红发放日</th></tr>
<tr><td colspan="5">暂无分红信息!</td></tr>
</table>
<table>
<tr><th>年份</th><th>拆分折算日</th><th>拆分类型</th><th>拆分折算比例</th></tr>
<tr><td colspan="4">暂无拆分信息!</td></tr>
</table>
"""


class TestFundEvents:
    """F10 分红送配页解析：分红取除息日并按每10份折每份，拆分取折算比例。"""

    def test_parse_dividend_and_split(self) -> None:
        out = _parse_fhsp_html(_DIV_HTML)
        assert out.warnings == []
        divs = [e for e in out.events if e.kind == EVENT_DIVIDEND]
        splits = [e for e in out.events if e.kind == EVENT_SPLIT]
        # 取除息日（2007-01-12），不是权益登记日；8.31 元/10 份 -> 0.831/份
        assert [(d.day.isoformat(), d.value) for d in divs] == [
            ("2007-01-12", Decimal("0.831")),
            ("2025-09-22", Decimal("0.01")),
        ]
        assert [(s.day.isoformat(), s.value) for s in splits] == [
            ("2021-10-22", Decimal("2.0000")),
        ]

    def test_empty_tables_are_not_warnings(self) -> None:
        out = _parse_fhsp_html(_EMPTY_HTML)
        assert out.events == []
        assert out.warnings == []

    def test_unknown_layout_warns(self) -> None:
        out = _parse_fhsp_html("<html><body>nothing</body></html>")
        assert out.events == []
        assert out.warnings and "未找到" in out.warnings[0]

    def test_fetch_events_uses_fhsp_url(self) -> None:
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, text=_DIV_HTML)

        p = FundDataProvider(client=_client(handler))
        try:
            out = p.fetch_events("000001")
            assert len(out.events) == 3
            assert "fhsp_000001.html" in seen["url"]
        finally:
            p.close()

    def test_fetch_events_rejects_bad_code(self) -> None:
        p = FundDataProvider(client=_client(lambda r: httpx.Response(200, text="")))
        try:
            with pytest.raises(FundDataSourceError):
                p.fetch_events("ABC")
        finally:
            p.close()

