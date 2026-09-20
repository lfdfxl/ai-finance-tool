"""数据源 Provider 单元测试。

用途: 验证示例数据的确定性、东财接口解析与广发 provider 的诚实降级行为。
模块: tests.unit.test_providers
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: httpx.MockTransport（不发真实网络请求）
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.datasource.base import ProviderUnavailableError
from app.datasource.eastmoney import EastmoneyProvider, build_secid
from app.datasource.gfskills import GfSkillsProvider
from app.datasource.sample import SampleProvider
from app.domain.enums import Adjust, Market


class TestBuildSecid:
    """secid 构造规则。"""

    @pytest.mark.parametrize(
        "code,expected",
        [("600519", "1.600519"), ("688981", "1.688981"), ("000001", "0.000001"),
         ("300750", "0.300750"), ("430047", "0.430047")],
    )
    def test_a_share_prefixes(self, code: str, expected: str) -> None:
        """沪市前缀 1，深市/北交所前缀 0。"""
        assert build_secid(Market.A_SHARE, code) == expected

    def test_hk_prefix(self) -> None:
        """港股前缀 116。"""
        assert build_secid(Market.HK, "00700") == "116.00700"

    def test_unknown_prefix_raises(self) -> None:
        """无法识别的 A 股代码前缀抛 ValueError。"""
        with pytest.raises(ValueError):
            build_secid(Market.A_SHARE, "700000")


class TestSampleProvider:
    """示例数据源行为。"""

    def test_is_marked_available(self) -> None:
        """示例数据源恒可用。"""
        assert SampleProvider().available() is True

    def test_search_by_pinyin_initials(self) -> None:
        """拼音首字母可命中。"""
        hits = SampleProvider().search("ZSYH", None, 5)
        assert hits and hits[0].code == "600036"

    def test_search_by_name(self) -> None:
        """中文名称可命中。"""
        hits = SampleProvider().search("腾讯", None, 5)
        assert hits and hits[0].market is Market.HK

    def test_search_market_filter(self) -> None:
        """市场过滤生效。"""
        assert SampleProvider().search("YH", Market.HK, 10) == []
        assert SampleProvider().search("600519", Market.HK, 10) == []

    def test_search_limit(self) -> None:
        """返回条数受限。"""
        assert len(SampleProvider().search("6", None, 2)) <= 2

    def test_fetch_is_deterministic(self) -> None:
        """相同入参两次取数结果完全一致。"""
        p = SampleProvider()
        a = p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2025, 1, 1), date(2025, 3, 31), Adjust.QFQ)
        b = p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2025, 1, 1), date(2025, 3, 31), Adjust.QFQ)
        assert [r.close_price for r in a.rows] == [r.close_price for r in b.rows]

    def test_fetch_skips_weekends_and_marks_sample(self) -> None:
        """仅工作日有数据，且全部标记为示例数据。"""
        p = SampleProvider()
        res = p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2025, 1, 1), date(2025, 1, 31), Adjust.QFQ)
        assert res.is_sample is True
        assert all(r.is_sample for r in res.rows)
        assert all(r.trade_date.weekday() < 5 for r in res.rows)
        assert res.warnings, "示例数据必须带显著提示"

    def test_fetch_all_values_are_decimal(self) -> None:
        """所有数值均为 Decimal，禁止 float 外泄。"""
        p = SampleProvider()
        res = p.fetch_daily(Market.HK, "00700", "腾讯控股", date(2025, 1, 1), date(2025, 1, 10), Adjust.QFQ)
        for r in res.rows:
            assert isinstance(r.close_price, Decimal)
            assert isinstance(r.pe_ttm, Decimal)
            assert isinstance(r.pb_mrq, Decimal)

    def test_hfq_differs_from_qfq(self) -> None:
        """后复权与默认口径数值不同，体现接口形态。"""
        p = SampleProvider()
        qfq = p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2025, 1, 1), date(2025, 1, 10), Adjust.QFQ)
        hfq = p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2025, 1, 1), date(2025, 1, 10), Adjust.HFQ)
        assert qfq.rows[0].adjusted_close != hfq.rows[0].adjusted_close

    def test_prices_stay_positive(self) -> None:
        """长区间随机游走不应产生非正价格。"""
        p = SampleProvider()
        res = p.fetch_daily(Market.A_SHARE, "000776", "广发证券", date(2016, 1, 1), date(2026, 1, 1), Adjust.QFQ)
        assert res.rows
        assert all(r.close_price > 0 for r in res.rows)

    def test_valuation_stays_positive(self) -> None:
        """示例 PE/PB 必须恒为正，避免出现负 PB 这类不合常识的展示值。"""
        p = SampleProvider()
        res = p.fetch_daily(Market.HK, "00700", "腾讯控股", date(2016, 1, 1), date(2026, 1, 1), Adjust.QFQ)
        assert res.rows
        assert all(r.pe_ttm > 0 for r in res.rows)
        assert all(r.pb_mrq > 0 for r in res.rows)


class TestEastmoneyParsing:
    """东财接口解析（使用 MockTransport，不发真实请求）。"""

    def _client(self, handler) -> httpx.Client:
        """构造带 MockTransport 的 httpx 客户端。"""
        return httpx.Client(transport=httpx.MockTransport(handler), timeout=5)

    def test_search_maps_classify_to_market(self) -> None:
        """Classify=AStock -> A_SHARE，Classify=HK -> HK，其它类型被丢弃。"""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={
                "QuotationCodeTable": {"Data": [
                    {"Code": "600036", "Name": "招商银行", "PinYin": "ZSYH", "Classify": "AStock", "QuoteID": "1.600036"},
                    {"Code": "00700", "Name": "腾讯控股", "PinYin": "TXKG", "Classify": "HK", "QuoteID": "116.00700"},
                    {"Code": "161722", "Name": "招商丰泰LOF", "PinYin": "ZSTLOF", "Classify": "Fund", "QuoteID": "0.161722"},
                    {"Code": "200024", "Name": "招商局B(退市)", "PinYin": "ZSJB", "Classify": "AStock", "QuoteID": "0.200024"},
                ]}
            })

        p = EastmoneyProvider(client=self._client(handler))
        hits = p.search("招商", None, 10)
        codes = [h.code for h in hits]
        assert codes == ["600036", "00700"], "基金与退市标的应被过滤"

    def test_search_respects_market_filter(self) -> None:
        """市场过滤生效。"""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"QuotationCodeTable": {"Data": [
                {"Code": "600036", "Name": "招商银行", "PinYin": "ZSYH", "Classify": "AStock"},
                {"Code": "00700", "Name": "腾讯控股", "PinYin": "TXKG", "Classify": "HK"},
            ]}})

        p = EastmoneyProvider(client=self._client(handler))
        assert [h.code for h in p.search("x", Market.HK, 10)] == ["00700"]

    def test_kline_parsing_and_adjust_param(self) -> None:
        """K 线按 f51..f58 顺序解析，且 fqt 随 adjust 变化。"""
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["fqt"] = request.url.params.get("fqt")
            seen["secid"] = request.url.params.get("secid")
            return httpx.Response(200, json={"data": {"klines": [
                "2026-09-01,446.400,441.400,447.600,440.600,20289781,8990301696.000,1.55",
                "2026-09-02,439.000,438.200,441.400,435.000,21341328,9336637696.000,1.45",
            ]}})

        p = EastmoneyProvider(client=self._client(handler))
        result = p._fetch_kline("116.00700", date(2026, 9, 1), date(2026, 9, 2), Adjust.HFQ)
        assert result[date(2026, 9, 1)] == Decimal("441.400")
        assert result[date(2026, 9, 2)] == Decimal("438.200")
        assert seen["fqt"] == "2", "HFQ 应映射到 fqt=2"
        assert seen["secid"] == "116.00700"

    def test_adjust_to_fqt_mapping(self) -> None:
        """三种复权方式的 fqt 映射正确。"""
        seen = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.params.get("fqt"))
            return httpx.Response(200, json={"data": {"klines": ["2026-09-01,1,2,3,0.5,1,1,1"]}})

        p = EastmoneyProvider(client=self._client(handler))
        for adj in (Adjust.NONE, Adjust.QFQ, Adjust.HFQ):
            p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 1), adj)
        assert seen == ["0", "1", "2"]

    def test_a_share_valuation_pagination(self) -> None:
        """估值接口按 pages 翻页并聚合全部数据。"""
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            page = int(request.url.params.get("pageNumber"))
            rows = (
                [{"TRADE_DATE": "2024-01-02 00:00:00", "PE_TTM": "5.99", "PB_MRQ": "0.74"}]
                if page == 1 else
                [{"TRADE_DATE": "2024-01-03 00:00:00", "PE_TTM": "6.05", "PB_MRQ": "0.75"}]
            )
            return httpx.Response(200, json={"result": {"data": rows, "pages": 2, "count": 2}, "success": True})

        p = EastmoneyProvider(client=self._client(handler))
        out = p._fetch_a_share_valuation("600000", date(2024, 1, 1), date(2024, 1, 31))
        assert calls["n"] == 2, "应翻满 2 页"
        assert len(out) == 2
        assert out[date(2024, 1, 2)][0] == Decimal("5.99")
        assert out[date(2024, 1, 3)][1] == Decimal("0.75")

    def test_valuation_empty_result(self) -> None:
        """上游返回空数据时返回空字典而非报错。"""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"result": None, "success": False, "code": 9201})

        p = EastmoneyProvider(client=self._client(handler))
        assert p._fetch_a_share_valuation("00700", date(2024, 1, 1), date(2024, 1, 31)) == {}

    def test_hk_fetch_refuses_to_fabricate_valuation_series(self) -> None:
        """港股 PE/PB 必须置空并告警——绝不把「当前快照」当成历史序列。

        背景: RPT_HKF10_FN_MAININDICATOR 的 PE_TTM/PB_TTM 实测为最新快照
        重复填充到每一行历史报告期（00700.HK 自 2001 至 2026 行行相同），
        不是时点值，用作历史序列即为伪造数据。
        """

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"data": {"klines": [
                "2026-06-30,440,441,445,438,1000,2000,1.5",
                "2026-07-01,441,442,446,439,1000,2000,1.5",
            ]}})

        p = EastmoneyProvider(client=self._client(handler))
        res = p.fetch_daily(Market.HK, "00700", "腾讯控股", date(2026, 6, 30), date(2026, 7, 1), Adjust.QFQ)

        assert res.is_sample is False
        assert res.granularity["pe"] == "UNAVAILABLE"
        assert res.granularity["pb"] == "UNAVAILABLE"
        assert any("港股" in w and "PE/PB" in w for w in res.warnings)
        # 价格必须有值
        assert all(r.close_price is not None for r in res.rows)
        # PE/PB 必须全空，且不得被填充
        assert all(r.pe_ttm is None and r.pb_mrq is None for r in res.rows)

    def test_hk_fetch_does_not_call_f10_endpoint(self) -> None:
        """港股取数不得触碰已被排除的 F10 估值接口。"""
        urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            urls.append(str(request.url))
            return httpx.Response(200, json={"data": {"klines": ["2026-07-01,441,442,446,439,1,1,1"]}})

        p = EastmoneyProvider(client=self._client(handler))
        p.fetch_daily(Market.HK, "00700", "腾讯控股", date(2026, 7, 1), date(2026, 7, 1), Adjust.QFQ)
        assert all("MAININDICATOR" not in u for u in urls), "不应调用被排除的港股 F10 估值接口"

    def test_hk_legacy_helper_is_documented_as_unused(self) -> None:
        """保留的 F10 辅助方法必须带有停用说明，避免后人误用。"""
        doc = EastmoneyProvider._fetch_hk_valuation.__doc__ or ""
        assert "已停用" in doc
        assert "伪造" in doc

    def test_retry_then_success(self) -> None:
        """前两次失败后重试成功。"""
        state = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            state["n"] += 1
            if state["n"] < 3:
                raise httpx.ConnectError("boom")
            return httpx.Response(200, json={"data": {"klines": []}})

        p = EastmoneyProvider(client=self._client(handler), max_retries=2)
        assert p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ) == {}
        assert state["n"] == 3

    def test_exhausted_retries_raise_provider_unavailable(self) -> None:
        """重试耗尽抛 ProviderUnavailableError。"""

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        p = EastmoneyProvider(client=self._client(handler), max_retries=1)
        with pytest.raises(ProviderUnavailableError):
            p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)

    def test_rate_limited_raises_immediately(self) -> None:
        """429 立即抛出，不重试。"""
        state = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            state["n"] += 1
            return httpx.Response(429)

        p = EastmoneyProvider(client=self._client(handler), max_retries=3)
        with pytest.raises(ProviderUnavailableError):
            p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)
        assert state["n"] == 1


class TestKlineHostFallback:
    """K 线主机级回退。

    背景（实测）: ``push2his.eastmoney.com`` 的 DNS 只指向 2 个后端 IP，而编号节点
    指向 5 个。曾观测到裸域名与 ``7.`` 节点连续 0/4 被
    ``Server disconnected without sending a response`` 掐断，同时刻其余 11 个编号节点
    4/4 正常、``searchapi``/``datacenter-web`` 均可达 —— 是**单节点**故障。
    若无主机回退，这条链会因一个坏节点全灭，前端只会看到「数据源暂时不可用」。
    """

    def _client(self, handler) -> httpx.Client:
        """构造带 MockTransport 的 httpx 客户端。"""
        return httpx.Client(transport=httpx.MockTransport(handler), timeout=5)

    def test_falls_back_to_next_host_on_disconnect(self) -> None:
        """首个主机被掐断时，自动切到下一个候选主机并取到数据。"""
        hosts_hit: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            host = request.url.host
            hosts_hit.append(host)
            if host == "broken.test":
                # 复现真实故障：TCP 层被断开，而非超时
                raise httpx.RemoteProtocolError(
                    "Server disconnected without sending a response."
                )
            return httpx.Response(200, json={"data": {"klines": [
                "2026-09-01,5.22,5.19,5.24,5.16,454208,264614682.00,1.54",
            ]}})

        p = EastmoneyProvider(
            client=self._client(handler),
            kline_hosts=["broken.test", "healthy.test"],
        )
        result = p._fetch_kline("1.601766", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)

        assert result == {date(2026, 9, 1): Decimal("5.19")}, "应取到备用主机的真实数据"
        assert hosts_hit[0] == "broken.test", "应先试主入口"
        assert "healthy.test" in hosts_hit, "坏节点之后应切换主机"
        assert "broken.test" not in hosts_hit[hosts_hit.index("healthy.test"):], \
            "切到健康主机后不应再回头试坏节点"

    def test_all_hosts_down_raises_with_every_host_listed(self) -> None:
        """全部候选主机都挂时抛 ProviderUnavailableError，且错误里列出每个主机。"""
        hosts_hit: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            hosts_hit.append(request.url.host)
            raise httpx.RemoteProtocolError("down")

        p = EastmoneyProvider(
            client=self._client(handler),
            max_retries=0,
            kline_hosts=["h1.test", "h2.test", "h3.test"],
        )
        with pytest.raises(ProviderUnavailableError) as ei:
            p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)

        assert sorted(set(hosts_hit)) == ["h1.test", "h2.test", "h3.test"], "每个候选都该被试过"
        msg = str(ei.value)
        for h in ("h1.test", "h2.test", "h3.test"):
            assert h in msg, f"错误信息应包含失败主机 {h}"

    def test_empty_klines_does_not_trigger_fallback(self) -> None:
        """「区间内无数据」是合法答案，不得因此换主机空跑。"""
        hosts_hit: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            hosts_hit.append(request.url.host)
            return httpx.Response(200, json={"data": {"klines": []}})

        p = EastmoneyProvider(
            client=self._client(handler),
            kline_hosts=["h1.test", "h2.test", "h3.test"],
        )
        assert p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ) == {}
        assert hosts_hit == ["h1.test"], "空结果只该请求一次，不应回退"

    def test_rate_limit_does_not_trigger_fallback(self) -> None:
        """429 是全局条件，换主机没有意义，应直接抛出。"""
        hosts_hit: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            hosts_hit.append(request.url.host)
            return httpx.Response(429)

        p = EastmoneyProvider(
            client=self._client(handler),
            max_retries=3,
            kline_hosts=["h1.test", "h2.test"],
        )
        with pytest.raises(ProviderUnavailableError):
            p._fetch_kline("1.600000", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)
        assert hosts_hit == ["h1.test"], "限流时只该打一次，不换主机"

    def test_successful_fallback_is_logged(self, caplog) -> None:
        """回退「命中」要留痕。

        反面教训: 失败候选各记一条日志、成功候选原本一条都不记，
        看到「连续失败 + 取数完成」就会误判成「主入口已恢复」——
        实际是某个备用候选顶着。故命中非首个候选时必须记一行。
        """
        import logging

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "broken.test":
                raise httpx.RemoteProtocolError("Server disconnected")
            return httpx.Response(200, json={"data": {"klines": [
                "2026-09-01,5.22,5.19,5.24,5.16,1,1,1"]}})

        p = EastmoneyProvider(
            client=self._client(handler),
            kline_hosts=["broken.test", "healthy.test"],
        )
        with caplog.at_level(logging.INFO, logger="app.datasource.eastmoney"):
            p._fetch_kline("1.601766", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ)

        assert any(
            "回退命中" in r.message and "healthy.test" in r.message for r in caplog.records
        ), "回退命中备用主机必须留下来可观测的日志"

    def test_default_hosts_are_all_push2his_numbered_or_bare(self) -> None:
        """默认候选主机必须都是 push2his 家族，避免误配到别的主机。"""
        from app.datasource.eastmoney import _KLINE_HOSTS

        bare = "push2his.eastmoney.com"
        assert _KLINE_HOSTS[0] == bare
        assert len(_KLINE_HOSTS) >= 2, "至少要有主入口 + 备用节点"
        assert len(set(_KLINE_HOSTS)) == len(_KLINE_HOSTS), "候选不应重复"
        assert all(
            h == bare or h.endswith(f".{bare}") for h in _KLINE_HOSTS
        ), f"候选主机必须属于 push2his 家族，实际: {_KLINE_HOSTS}"


class TestTencentKlineFallback:
    """东财 K 线被拦截时回退腾讯财经。

    背景（实测）: 东财 kline 属**路径级**易受拦截的接口 —— TCP 443 握手正常、
    同域 `/api/qt/stock/search` 与估值接口均 200，唯独
    `/api/qt/stock/kline/get` 的请求被丢弃且状态持续。项目原先是单一 K 线来源，
    一被拦则未缓存标的全部 503。故加腾讯为备用来源，并在来源标识中如实区分。
    """

    def _client(self, handler) -> httpx.Client:
        """构造带 MockTransport 的 httpx 客户端。"""
        return httpx.Client(transport=httpx.MockTransport(handler), timeout=5)

    @staticmethod
    def _is_valuation(request: httpx.Request) -> bool:
        """判断是否打的是估值报表接口（真实环境里它**没有**被拦截）。"""
        return "datacenter" in request.url.host

    @staticmethod
    def _valuation_payload() -> dict:
        """估值接口的空响应（本类测试不关心 PE/PB 数值）。"""
        return {"result": {"data": [], "pages": 1, "count": 0}, "success": True}

    @staticmethod
    def _tencent_payload(rows: list, key: str = "qfqday", symbol: str = "sh601766") -> dict:
        """构造腾讯 fqkline 形状的响应。"""
        return {"code": 0, "msg": "", "data": {symbol: {key: rows}}}

    def test_falls_back_to_tencent_when_eastmoney_kline_is_blocked(self) -> None:
        """东财 K 线全部主机被掐断时，价格改用腾讯，且来源标识如实标注。"""
        seen_urls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            if self._is_valuation(request):
                # 真实环境里估值接口没有被拦截，仍应由东财提供
                return httpx.Response(200, json=self._valuation_payload())
            if "gtimg.cn" not in request.url.host:
                # 其余（即所有东财 K 线候选主机）都被掐断
                raise httpx.RemoteProtocolError("Server disconnected")
            # 腾讯：不复权走 day 节点，前复权走 qfqday 节点
            param = request.url.params.get("param", "")
            key = "qfqday" if param.endswith("qfq") else "day"
            return httpx.Response(200, json=self._tencent_payload(
                [["2026-09-01", "6.06", "6.10", "6.17", "6.06", "1771203.000"],
                 ["2026-09-02", "6.11", "6.03", "6.13", "6.01", "872511.000"]],
                key=key,
            ))

        p = EastmoneyProvider(
            client=self._client(handler),
            max_retries=0,
            kline_hosts=["broken1.test", "broken2.test"],
        )
        res = p.fetch_daily(
            Market.A_SHARE, "601766", "中国中车", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ
        )

        assert res.rows, "腾讯回退后应有数据"
        assert res.provider == "eastmoney+tencent", "provider 必须如实反映复合来源"
        assert res.sources["price"] == "tencent:kline", "价格来源必须是 tencent:kline"
        # 估值仍来自东财，来源串不能把两者混为一谈
        assert res.sources["pe"] == "eastmoney:valuation"
        assert res.rows[0].source.startswith("tencent:kline"), res.rows[0].source
        assert any("腾讯" in w for w in res.warnings), "回退必须给出显著提示"
        assert any("gu.qq.com" in u or "gtimg.cn" in u for u in seen_urls), "应真正请求了腾讯"

    def test_unadjusted_and_adjusted_series_come_from_same_vendor(self) -> None:
        """复权与不复权两条序列必须同源 —— 否则同图混两家口径。

        东财 QFQ 成功但不复权失败时，整体改用腾讯，不混用。
        """
        state = {"em_calls": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if self._is_valuation(request):
                return httpx.Response(200, json=self._valuation_payload())
            if "gtimg.cn" not in request.url.host:
                state["em_calls"] += 1
                # 第 1 次（QFQ）成功，第 2 次（不复权）失败
                if state["em_calls"] == 1:
                    return httpx.Response(200, json={"data": {"klines": [
                        "2026-09-01,6.06,6.10,6.17,6.06,1,1,1"]}})
                raise httpx.RemoteProtocolError("Server disconnected")
            param = request.url.params.get("param", "")
            key = "qfqday" if param.endswith("qfq") else "day"
            return httpx.Response(200, json=self._tencent_payload(
                [["2026-09-01", "9.99", "9.99", "9.99", "9.99", "1"]], key=key
            ))

        p = EastmoneyProvider(
            client=self._client(handler), max_retries=0, kline_hosts=["h.test"]
        )
        res = p.fetch_daily(
            Market.A_SHARE, "601766", "中国中车", date(2026, 9, 1), date(2026, 9, 1), Adjust.QFQ
        )

        assert res.sources["price"] == "tencent:kline"
        assert all(r.source.startswith("tencent:kline") for r in res.rows), \
            "东财只成功了一半时，不应把两家数据拼在同一行"

    def test_tencent_paginates_backwards_for_long_ranges(self) -> None:
        """腾讯单次上限 640 根，长区间必须反向分页直到覆盖 start。"""
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            param = request.url.params.get("param", "")
            calls.append(param)
            end = param.split(",")[3]
            if "gtimg.cn" not in request.url.host:
                raise httpx.RemoteProtocolError("Server disconnected")
            # 第一页回 640 根（覆盖 2024-01-24 起）；第二页回更早的一段
            if end >= "2026-01-01":
                rows = [["2024-01-24", "4.54", "4.75", "4.76", "4.53", "1"]] + [
                    [f"2025-{(m % 12) + 1:02d}-{(d % 28) + 1:02d}", "1", "2", "3", "0.5", "1"]
                    for m in range(12) for d in range(50)
                ][:639]
            else:
                rows = [["2023-09-18", "5.22", "5.19", "5.24", "5.16", "1"]]
            key = "qfqday" if param.endswith("qfq") else "day"
            return httpx.Response(200, json=self._tencent_payload(rows, key=key))

        p = EastmoneyProvider(
            client=self._client(handler), max_retries=0, kline_hosts=["h.test"]
        )
        series, _warns = p._fetch_kline_tencent(
            Market.A_SHARE, "601766", date(2023, 9, 16), date(2026, 9, 16), Adjust.QFQ
        )
        assert len(calls) >= 2, f"长区间应触发反向分页, 实际请求 {calls}"
        assert date(2023, 9, 18) in series, "第二页的更早数据应被合并进来"
        assert any(",2023-09-16," in c for c in calls), "分页起点应仍是原 start"

    def test_tencent_symbol_mapping(self) -> None:
        """代码前缀映射: 沪 sh / 深 sz / 北交所 bj / 港股 hk。"""
        p = EastmoneyProvider(client=self._client(lambda r: httpx.Response(200, json={})))
        assert p._tencent_symbol(Market.A_SHARE, "601766") == "sh601766"
        assert p._tencent_symbol(Market.A_SHARE, "000001") == "sz000001"
        assert p._tencent_symbol(Market.A_SHARE, "300750") == "sz300750"
        assert p._tencent_symbol(Market.A_SHARE, "430047") == "bj430047"
        assert p._tencent_symbol(Market.HK, "00700") == "hk00700"

    def test_tencent_missing_adjust_node_warns_instead_of_silently_using_day(self) -> None:
        """港股实测只回 day 节点 —— 必须告警，不能把不复权当成前复权静默使用。"""
        def handler(request: httpx.Request) -> httpx.Response:
            if "gtimg.cn" not in request.url.host:
                raise httpx.RemoteProtocolError("Server disconnected")
            return httpx.Response(200, json=self._tencent_payload(
                [["2026-09-01", "490.0", "491.0", "492.0", "489.0", "1"]],
                key="day", symbol="hk00700",
            ))

        p = EastmoneyProvider(
            client=self._client(handler), max_retries=0, kline_hosts=["h.test"]
        )
        series, warns = p._fetch_kline_tencent(
            Market.HK, "00700", date(2026, 9, 1), date(2026, 9, 2), Adjust.QFQ
        )
        assert series, "应接受 day 节点的数据"
        assert any("qfqday" in w and "day" in w for w in warns), \
            "口径回退必须有明确告警"


class TestGfSkillsProvider:
    """广发 provider 的诚实降级行为（绝不伪造数据）。"""

    def test_unavailable_without_key(self) -> None:
        """未配置 Key 时不可用。"""
        assert GfSkillsProvider(apikey="").available() is False

    def test_available_with_key(self) -> None:
        """配置 Key 后可用。"""
        assert GfSkillsProvider(apikey="dummy-key").available() is True

    def test_search_without_key_raises(self) -> None:
        """未配置 Key 时搜索抛异常，由注册表降级。"""
        with pytest.raises(ProviderUnavailableError):
            GfSkillsProvider(apikey="").search("招商", None, 5)

    def test_fetch_daily_refuses_to_fabricate(self) -> None:
        """历史序列接口未确认时拒绝返回任何数据（核心合规断言）。"""
        p = GfSkillsProvider(apikey="dummy-key")
        with pytest.raises(ProviderUnavailableError) as ei:
            p.fetch_daily(Market.A_SHARE, "600519", "贵州茅台", date(2026, 1, 1), date(2026, 6, 30), Adjust.QFQ)
        assert "未提供历史日频" in str(ei.value)

    def test_token_required_message_detected(self) -> None:
        """上游以 200 + 'token is required' 表达鉴权失败时能被识别。"""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"message": "token is required"})

        p = GfSkillsProvider(apikey="bad", client=httpx.Client(transport=httpx.MockTransport(handler)))
        with pytest.raises(ProviderUnavailableError):
            p.search("招商", None, 5)

    def test_search_parses_secucode(self) -> None:
        """secuCode 的交易所后缀正确映射到市场。"""

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"errCode": 0, "data": [
                {"secuCode": "600036.SH", "secuName": "招商银行", "secuType": "A股"},
                {"secuCode": "001979.SZ", "secuName": "招商蛇口", "secuType": "A股"},
                {"secuCode": "00939.HK", "secuName": "建设银行", "secuType": "港股"},
                {"secuCode": "161722.SZ", "secuName": "招商丰泰LOF", "secuType": "基金"},
                {"secuCode": "801780.SECT", "secuName": "银行板块", "secuType": "行业板块"},
            ]})

        p = GfSkillsProvider(apikey="k", client=httpx.Client(transport=httpx.MockTransport(handler)))
        hits = p.search("招商", None, 10)
        assert {h.code for h in hits} == {"600036", "001979", "00939"}
        assert {h.market for h in hits} == {Market.A_SHARE, Market.HK}
