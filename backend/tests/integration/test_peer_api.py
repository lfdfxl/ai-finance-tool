"""同业对比接口的集成测试。

用途: 验证 HTTP 层（信封、参数校验、缓存标记）与服务的接线，
      数据源替换为确定性假实现，不触网。
模块: tests.integration.test_peer_api
作者: WorkBuddy
创建/更新时间: 2026-10-27
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Sequence

from fastapi.testclient import TestClient

from app.datasource.peer import (
    BoardMember,
    FinancialReport,
    IndustryMembership,
    Quote,
)
from app.service.peer_service import PeerService
from tests.conftest import unwrap


class _FakePeerProvider:
    """最小可用的同业数据源假实现。"""

    def fetch_quotes(self, codes: Sequence[str]) -> Dict[str, Quote]:
        return {c: _q(c, _NAMES.get(c, c)) for c in codes if c in _NAMES}

    def fetch_industries(self, codes: Sequence[str]) -> Dict[str, IndustryMembership]:
        return {
            c: IndustryMembership(
                code=c, board_code="1277", board_name="白酒Ⅱ",
                parent_name="食品饮料", level=2,
            )
            for c in codes
            if c in _NAMES
        }

    def fetch_financials_bulk(self, codes: Sequence[str]) -> Dict[str, FinancialReport]:
        return {c: _r(c) for c in codes if c in _NAMES}

    def fetch_board_members(self, board_code: str) -> List[BoardMember]:
        return [
            BoardMember(code=c, name=n, secucode=f"{c}.SH")
            for c, n in _NAMES.items()
        ]


_NAMES = {"600519": "贵州茅台", "000858": "五粮液", "600809": "山西汾酒"}
_PE = {"600519": "20.72", "000858": "22.44", "600809": "13.78"}


def _q(code: str, name: str) -> Quote:
    """构造行情。"""
    price = Decimal("100")
    return Quote(
        code=code, name=name, price=price, prev_close=price, change=Decimal("0"),
        change_pct=Decimal("1.23"), high=price, low=price,
        amount=Decimal("1000000000"), turnover_rate=Decimal("0.50"),
        volume_ratio=Decimal("1.10"), amplitude=Decimal("2.00"),
        pe_ttm=Decimal(_PE[code]), pe_dynamic=Decimal(_PE[code]),
        pe_static=Decimal(_PE[code]), pb=Decimal("3.00"),
        total_mcap=Decimal("100000000000"), float_mcap=Decimal("100000000000"),
        high_52w=price * 2, low_52w=price / 2,
        total_shares=Decimal("1000000000"), float_shares=Decimal("1000000000"),
        quote_time="2026-10-26 15:00:00",
    )


def _r(code: str) -> FinancialReport:
    """构造财报。"""
    return FinancialReport(
        code=code, report_date="2026-06-30", report_name="2026中报",
        roe=Decimal("15.00"), gross_margin=Decimal("80.00"),
        net_margin=Decimal("30.00"), debt_ratio=Decimal("20.00"),
        revenue_growth=Decimal("10.00"), profit_growth=Decimal("8.00"),
        revenue=Decimal("1000000000"), net_profit=Decimal("300000000"),
        eps=Decimal("1.00"), bps=Decimal("10.00"),
    )


class TestPeerCompareApi:
    """接口契约。"""

    def test_ok_envelope_and_shape(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            c.app.state.container.peer_service = PeerService(
                _FakePeerProvider(), today=date(2026, 10, 27)
            )
            resp = c.get(
                "/api/v1/stocks/peer-compare",
                params={"codes": "600519,000858,600809"},
            )
            data = unwrap(resp)
            assert data["asOf"] == "2026-10-27"
            assert len(data["metrics"]) == 17
            assert [s["code"] for s in data["stocks"]] == ["600519", "000858", "600809"]
            assert data["primaryIndustryCode"] == "1277"
            assert data["industries"][0]["name"] == "白酒Ⅱ"
            assert data["disclaimer"]
            assert data["sources"]["quote"].startswith("tencent")
            # 数值一律字符串
            assert isinstance(data["stocks"][0]["metrics"]["peTtm"], str)
            assert data["stocks"][0]["metrics"]["peTtm"] == "20.72"

    def test_rank_present_for_ranked_metrics(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            c.app.state.container.peer_service = PeerService(
                _FakePeerProvider(), today=date(2026, 10, 27)
            )
            data = unwrap(c.get(
                "/api/v1/stocks/peer-compare", params={"codes": "600519,600809"}
            ))
            ranks = data["stocks"][1]["ranks"]
            # 600809 PE=13.78 最低 → 第 1
            assert ranks["peTtm"]["rank"] == 1
            assert ranks["peTtm"]["total"] == 3

    def test_cache_flag(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            c.app.state.container.peer_service = PeerService(
                _FakePeerProvider(), today=date(2026, 10, 27)
            )
            url = "/api/v1/stocks/peer-compare"
            params = {"codes": "600519,000858"}
            first = unwrap(c.get(url, params=params))
            second = unwrap(c.get(url, params=params))
            assert first["fromCache"] is False
            assert second["fromCache"] is True

    def test_single_code_rejected(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            resp = c.get(
                "/api/v1/stocks/peer-compare", params={"codes": "600519"}
            )
            assert resp.status_code == 400
            body = resp.json()
            assert body["code"] == "INVALID_PARAM"
            assert "至少选择 2 只" in body["message"]

    def test_bad_code_rejected(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            resp = c.get(
                "/api/v1/stocks/peer-compare", params={"codes": "600519,abc"}
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == "INVALID_PARAM"

    def test_too_many_codes_rejected(self, make_settings):
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            # 7 个**不同**代码才会触发上限；重复代码会先被去重
            resp = c.get(
                "/api/v1/stocks/peer-compare",
                params={"codes": "600519,000858,600809,600001,600002,600003,600004"},
            )
            assert resp.status_code == 400
            assert resp.json()["code"] == "INVALID_PARAM"
            assert "最多对比 6 只" in resp.json()["message"]

    def test_duplicate_codes_are_deduped(self, make_settings):
        """重复代码先去重，不应被误判为超量。"""
        make_settings()
        import app.main as main_module

        application = main_module.create_app()
        with TestClient(application) as c:
            c.app.state.container.peer_service = PeerService(
                _FakePeerProvider(), today=date(2026, 10, 27)
            )
            data = unwrap(c.get(
                "/api/v1/stocks/peer-compare",
                params={"codes": "600519,600519,000858"},
            ))
            assert [s["code"] for s in data["stocks"]] == ["600519", "000858"]
