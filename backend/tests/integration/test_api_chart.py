"""估值图表接口集成测试。

用途: 验证 /valuation-chart 的数据点、估值带、口径元信息、错误码与复权行为。
模块: tests.integration.test_api_chart
作者: WorkBuddy
创建/更新/update: 2026-09-15

数值推导（FakeProvider 的固定序列）:
    10 个工作日，股价 100..109，PE 90..99，PB 1.5..2.4（步长 0.1）。
    线性插值分位数（pos = (n-1) * p）:
        股价  P80 = 107 + (108-107)*0.2 = 107.2   P50 = 104.5   P20 = 101.8
        PE    P80 =  97 + ( 98- 97)*0.2 =  97.2   P50 =  94.5   P20 =  91.8
        PB    P80 = 2.2 + (2.3-2.2)*0.2 = 2.22    P50 = 1.95    P20 = 1.68
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.datasource.base import StockHit
from app.domain.enums import Market
from tests.conftest import FakeProvider, build_rows, unwrap

#: 固定序列的起始日与长度（周一，恰好 10 个工作日）
START = date(2025, 1, 6)
DAYS = 10
START_S = "2025-01-06"
END_S = "2025-01-17"

HIT = StockHit(
    market=Market.A_SHARE, code="600519", name="贵州茅台",
    pinyin="GZMT", currency="CNY", source="fake",
)
HIT_HK = StockHit(
    market=Market.HK, code="00700", name="腾讯控股",
    pinyin="TXKG", currency="HKD", source="fake",
)


def _provider(**kwargs) -> FakeProvider:
    """构造带固定序列的 FakeProvider。"""
    return FakeProvider(
        rows=build_rows(START, DAYS),
        hits=[HIT, HIT_HK],
        **kwargs,
    )


def _chart(client, code: str = "600519", market: str = "A_SHARE", **params):
    """请求估值图表接口。"""
    q = {"start": START_S, "end": END_S}
    q.update(params)
    return client.get(f"/api/v1/stocks/{market}/{code}/valuation-chart", params=q)


class TestChartContract:
    """响应契约与结构。"""

    def test_response_shape(self, client_factory) -> None:
        """返回 stock / activeMetric / points / bands / meta / disclaimer。"""
        with client_factory([_provider()]) as c:
            data = unwrap(_chart(c))
            assert set(data.keys()) >= {"stock", "activeMetric", "points", "bands", "meta", "disclaimer"}
            assert data["stock"] == {
                "market": "A_SHARE", "code": "600519", "name": "贵州茅台", "currency": "CNY"
            }
            assert set(data["bands"].keys()) == {"price", "pe", "pb"}
            for metric in ("price", "pe", "pb"):
                assert set(data["bands"][metric].keys()) == {
                    "high",
                    "avg",
                    "low",
                    "sampleSize",
                    "filteredOut",
                    "current",
                    "currentPercentile",
                    "zScore",
                }

    def test_disclaimer_always_present(self, client_factory) -> None:
        """免责声明必须恒常返回。"""
        with client_factory([_provider()]) as c:
            data = unwrap(_chart(c))
            assert data["disclaimer"] == "数据仅供参考，不构成投资建议。行情可能延迟。"

    def test_points_ascending_and_complete(self, client_factory) -> None:
        """数据点按日期升序且字段齐全。"""
        with client_factory([_provider()]) as c:
            pts = unwrap(_chart(c))["points"]
            assert len(pts) == DAYS
            dates = [p["date"] for p in pts]
            assert dates == sorted(dates)
            assert all(set(p.keys()) == {"date", "price", "pe", "pb"} for p in pts)

    def test_values_are_strings_not_numbers(self, client_factory) -> None:
        """数值以字符串下发，避免前端浮点精度损失。"""
        with client_factory([_provider()]) as c:
            pts = unwrap(_chart(c))["points"]
            for p in pts:
                assert isinstance(p["price"], str)
                assert isinstance(p["pe"], str)
                assert isinstance(p["pb"], str)

    def test_active_metric_echoed(self, client_factory) -> None:
        """activeMetric 原样回显，且不影响 bands 全量返回。"""
        with client_factory([_provider()]) as c:
            data = unwrap(_chart(c, activeMetric="PB"))
            assert data["activeMetric"] == "PB"
            # 三个指标的估值线都应返回，切换按钮只需本地重绘
            assert data["bands"]["price"]["avg"] is not None
            assert data["bands"]["pe"]["avg"] is not None
            assert data["bands"]["pb"]["avg"] is not None


class TestBands:
    """估值带数值与口径。"""

    def test_default_percentile_values(self, client_factory) -> None:
        """默认 P80/P50/P20 的数值与手算一致（与板块、基金同口径）。"""
        with client_factory([_provider()]) as c:
            bands = unwrap(_chart(c))["bands"]
            assert bands["price"]["high"] == "107.2000"
            assert bands["price"]["avg"] == "104.5000"
            assert bands["price"]["low"] == "101.8000"

            assert bands["pe"]["high"] == "97.2000"
            assert bands["pe"]["avg"] == "94.5000"
            assert bands["pe"]["low"] == "91.8000"

            assert bands["pb"]["high"] == "2.2200"
            assert bands["pb"]["avg"] == "1.9500"
            assert bands["pb"]["low"] == "1.6800"

    def test_sample_size_reported(self, client_factory) -> None:
        """样本数正确上报。"""
        with client_factory([_provider()]) as c:
            bands = unwrap(_chart(c))["bands"]
            for metric in ("price", "pe", "pb"):
                assert bands[metric]["sampleSize"] == DAYS
                assert bands[metric]["filteredOut"] == 0

    def test_custom_percentiles(self, client_factory) -> None:
        """自定义分位点生效。"""
        with client_factory([_provider()]) as c:
            bands = unwrap(_chart(c, highPercentile="0.9", lowPercentile="0.1"))["bands"]["pe"]
            # pos = 9*0.9 = 8.1 -> 98 + (99-98)*0.1 = 98.1
            assert bands["high"] == "98.1000"
            # pos = 9*0.1 = 0.9 -> 90 + (91-90)*0.9 = 90.9
            assert bands["low"] == "90.9000"

    def test_negative_pe_excluded_from_bands(self, client_factory) -> None:
        """亏损股负 PE 不参与分位计算，但仍出现在数据点中。"""
        pe_series = [100, 110, -5, 120, 130, 140, 150, 160, 170, 180]
        prov = FakeProvider(
            rows=build_rows(START, DAYS, pe_series=pe_series),
            hits=[HIT],
        )
        with client_factory([prov]) as c:
            data = unwrap(_chart(c))
            # 9 个正样本参与，1 个被剔除
            assert data["bands"]["pe"]["sampleSize"] == 9
            assert data["bands"]["pe"]["filteredOut"] == 1
            # 负值点仍在序列中（原样显示，不补零也不抹掉）
            negatives = [p for p in data["points"] if p["pe"] and Decimal(p["pe"]) < 0]
            assert len(negatives) == 1
            # 若把负值错误纳入，P80 会明显偏小
            assert data["bands"]["pe"]["high"] != "138.0000"

    def test_current_stats_reported(self, client_factory) -> None:
        """当前值、分位、z 值与口径说明必须一起下发。"""
        with client_factory([_provider()]) as c:
            data = unwrap(_chart(c))
            pe = data["bands"]["pe"]
            assert pe["current"] == "99.0000"
            assert Decimal("0") <= Decimal(pe["currentPercentile"]) <= Decimal("1")
            assert pe["zScore"] is not None
            assert "参考区间即所选区间" in data["meta"]["bandNote"]

    def test_all_negative_pe_yields_no_bands(self, client_factory) -> None:
        """全为负 PE 时无法计算估值线，返回空值而非 0。"""
        prov = FakeProvider(
            rows=build_rows(START, DAYS, pe_series=[-1] * DAYS),
            hits=[HIT],
        )
        with client_factory([prov]) as c:
            data = unwrap(_chart(c))
            bands = data["bands"]["pe"]
            assert bands["high"] is None
            assert bands["avg"] is None
            assert bands["low"] is None
            assert bands["sampleSize"] == 0
            # 没有有效 PE 就没有 PE Band 曲线，前端降级回水平分位线
            assert data["priceBands"] is None

    def test_price_bands_curve_matches_points(self, client_factory) -> None:
        """股价 tab 的 PE Band 曲线必须与 points 等长，且等于 EPS×倍数。"""
        with client_factory([_provider()]) as c:
            data = unwrap(_chart(c))
            curve = data["priceBands"]
            assert curve is not None
            n = len(data["points"])
            assert len(curve["high"]) == len(curve["avg"]) == len(curve["low"]) == n
            assert curve["peMultiples"]["high"] == data["bands"]["pe"]["high"]

            # 逐点核对：价格 × 倍数 / PE。抽稀后仍应逐点成立（同一批 PE 分位）
            for point, high in zip(data["points"][:20], curve["high"][:20]):
                if point["pe"] is None or point["price"] is None:
                    assert high is None
                    continue
                expect = (
                    Decimal(point["price"])
                    * Decimal(data["bands"]["pe"]["high"])
                    / Decimal(point["pe"])
                )
                assert abs(Decimal(high) - expect) < Decimal("0.001")

    def test_price_bands_note_mentions_curve(self, client_factory) -> None:
        """口径说明要讲清股价是曲线、PE/PB 是水平线，并提示事后回看。"""
        with client_factory([_provider()]) as c:
            note = unwrap(_chart(c))["meta"]["bandNote"]
            assert "PE Band 曲线" in note
            assert "水平线" in note
            assert "事后回看" in note


class TestAdjustHandling:
    """复权口径。"""

    def test_adjust_echoed_in_meta(self, client_factory) -> None:
        """meta 反映实际生效的复权方式及中文文案。"""
        with client_factory([_provider()]) as c:
            meta = unwrap(_chart(c, adjust="NONE"))["meta"]
            assert meta["adjust"] == "NONE"
            assert meta["adjustLabel"] == "不复权（除权价）"
            assert meta["priceField"] == "close_price"

            meta = unwrap(_chart(c, adjust="QFQ"))["meta"]
            assert meta["adjustLabel"] == "前复权"
            assert meta["priceField"] == "adjusted_close"

    def test_all_adjust_values_accepted(self, client_factory) -> None:
        """三种复权方式均可用。"""
        with client_factory([_provider()]) as c:
            for adjust in ("QFQ", "NONE", "HFQ"):
                data = unwrap(_chart(c, adjust=adjust))
                assert data["meta"]["adjust"] == adjust
                assert len(data["points"]) == DAYS

    def test_invalid_adjust_rejected(self, client_factory) -> None:
        """非法复权方式返回 400。"""
        with client_factory([_provider()]) as c:
            assert _chart(c, adjust="BAD").status_code == 400


class TestMeta:
    """口径与来源元信息。"""

    def test_definitions(self, client_factory) -> None:
        """PE 口径 TTM、PB 口径 MRQ。"""
        with client_factory([_provider()]) as c:
            meta = unwrap(_chart(c))["meta"]
            assert meta["peDefinition"] == "TTM"
            assert meta["pbDefinition"] == "MRQ"
            assert meta["bandMethod"] == "QUANTILE"
            assert meta["highPercentile"] == "0.8"
            assert meta["lowPercentile"] == "0.2"

    def test_source_and_granularity(self, client_factory) -> None:
        """来源与粒度透传。"""
        with client_factory([_provider()]) as c:
            meta = unwrap(_chart(c))["meta"]
            assert meta["source"] == "fake"
            assert meta["peGranularity"] == "DAILY"
            assert meta["pbGranularity"] == "DAILY"
            assert meta["isSample"] is False
            assert meta["dataDate"] == END_S

    def test_sparse_pe_marked_as_report_period(self, client_factory) -> None:
        """PE 稀疏时粒度标记为报告期，避免用户误读为日频。"""
        rows = build_rows(START, DAYS)
        for r in rows[2:]:
            r.pe_ttm = None
        with client_factory([FakeProvider(rows=rows, hits=[HIT])]) as c:
            meta = unwrap(_chart(c))["meta"]
            assert meta["peGranularity"] == "REPORT_PERIOD"

    def test_sample_data_flagged(self, client_factory) -> None:
        """示例数据必须被标记，供前端强制展示角标。"""
        prov = FakeProvider(rows=build_rows(START, DAYS, source="sample"), hits=[HIT])
        prov.name = "sample"
        with client_factory([prov]) as c:
            meta = unwrap(_chart(c))["meta"]
            assert meta["isSample"] is True


class TestErrorCodes:
    """错误码。"""

    def test_stock_not_found(self, client_factory) -> None:
        """无法解析标的返回 404 STOCK_NOT_FOUND。"""
        with client_factory([FakeProvider(rows=[], hits=[])]) as c:
            resp = _chart(c)
            assert resp.status_code == 404
            assert resp.json()["code"] == "STOCK_NOT_FOUND"

    def test_no_data_returns_404(self, client_factory) -> None:
        """区间内无数据返回 404 NO_DATA。"""
        prov = FakeProvider(rows=build_rows(date(2020, 1, 1), 5), hits=[HIT])
        with client_factory([prov]) as c:
            resp = _chart(c)
            assert resp.status_code == 404
            assert resp.json()["code"] == "NO_DATA"

    def test_data_source_unavailable_returns_503(self, client_factory) -> None:
        """数据源全部不可用返回 503。"""
        with client_factory([FakeProvider(rows=[], hits=[HIT], available_=False)]) as c:
            resp = _chart(c)
            assert resp.status_code == 503
            assert resp.json()["code"] == "DATA_SOURCE_UNAVAILABLE"

    def test_invalid_code_length(self, client_factory) -> None:
        """代码长度不符返回 400。"""
        with client_factory([_provider()]) as c:
            assert _chart(c, code="60051").status_code == 400
            assert _chart(c, code="600519", market="HK").status_code == 400

    def test_start_after_end(self, client_factory) -> None:
        """起止倒置返回 400。"""
        with client_factory([_provider()]) as c:
            resp = c.get(
                "/api/v1/stocks/A_SHARE/600519/valuation-chart",
                params={"start": "2025-06-01", "end": "2025-01-01"},
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == "INVALID_PARAM"

    def test_span_over_20_years(self, client_factory) -> None:
        """跨度超限返回 400。"""
        with client_factory([_provider()]) as c:
            resp = c.get(
                "/api/v1/stocks/A_SHARE/600519/valuation-chart",
                params={"start": "2000-01-01", "end": "2026-01-01"},
            )
            assert resp.status_code == 400

    def test_missing_required_dates(self, client_factory) -> None:
        """缺少 start/end 返回 400。"""
        with client_factory([_provider()]) as c:
            assert c.get("/api/v1/stocks/A_SHARE/600519/valuation-chart").status_code == 400

    def test_error_envelope_has_request_id(self, client_factory) -> None:
        """错误响应同样携带 requestId，便于排障。"""
        with client_factory([FakeProvider(rows=[], hits=[])]) as c:
            body = _chart(c).json()
            assert set(body.keys()) == {"code", "message", "data", "requestId"}
            assert body["requestId"]
            assert body["data"] is None


class TestHkBehaviour:
    """港股特有行为。"""

    def test_hk_price_decimal_places(self, client_factory) -> None:
        """港股价格保留 3 位小数（由 DTO 原样透传，此处验证 marker）。"""
        prov = FakeProvider(rows=build_rows(START, DAYS), hits=[HIT_HK])
        with client_factory([prov]) as c:
            data = unwrap(_chart(c, code="00700", market="HK"))
            assert data["stock"]["currency"] == "HKD"
            assert data["stock"]["market"] == "HK"

    def test_hk_null_valuation_points_not_backfilled(self, client_factory) -> None:
        """港股非报告期 PE/PB 必须为 null，绝不插值填充。"""
        rows = build_rows(START, DAYS)
        for idx, r in enumerate(rows):
            if idx not in (0, 9):
                r.pe_ttm = None
                r.pb_mrq = None
        prov = FakeProvider(rows=rows, hits=[HIT_HK])
        with client_factory([prov]) as c:
            data = unwrap(_chart(c, code="00700", market="HK"))
            non_report = [p for p in data["points"] if p["date"] not in (START_S, END_S)]
            assert non_report, "应存在非报告期数据点"
            assert all(p["pe"] is None and p["pb"] is None for p in non_report)
            # 报告期点必须有值
            assert data["points"][0]["pe"] is not None
