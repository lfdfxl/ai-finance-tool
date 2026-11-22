"""财报接口集成测试（离线：注入 fake 数据源）。"""

from __future__ import annotations

from datetime import datetime
from typing import List

import pytest
from fastapi.testclient import TestClient

from app.datasource.base import ProviderUnavailableError
from app.datasource.finance import FinanceRawRow


def _rows(org_type: str, periods: int = 8) -> List[FinanceRawRow]:
    out: List[FinanceRawRow] = []
    base = 2026
    for i in range(periods):
        # 季度倒序：2026Q3 → 2026Q2 → 2026Q1 → 2025Q4 → ...
        month = [9, 6, 3, 12][i % 4]
        year = 2026 - (i // 4) - (1 if month == 12 else 0)
        values = {
            "SECURITY_NAME_ABBR": "测试股份",
            "TOTALOPERATEREVE": 1e9 * (periods - i),
            "PARENTNETPROFIT": 2e8 * (periods - i),
            "XSMLL": 40.0 + i * 0.1,
            "ROEJQ": 12.5 - i * 0.2,
            "TOTALOPERATEREVETZ": 8.5 - i * 0.1,
            "ZCFZL": 45.0 + i * 0.5,
            "LD": 1.8 - i * 0.02,
            "ZZCZZTS": 380.0 + i,
            "EPSJB": 3.2 - i * 0.1,
            "MGJYXJJE": 4.1 - i * 0.1,
            "BPS": 18.5 + i * 0.3,
            "NONPERLOAN": 1.2 + i * 0.01 if org_type == "银行" else None,
            "BLDKBBL": 210.0 if org_type == "银行" else None,
            "NEWCAPITALADER": 18.5 if org_type == "银行" else None,
            "TOTALDEPOSITS": 3.5e12 if org_type == "银行" else None,
            "GROSSLOANS": 2.8e12 if org_type == "银行" else None,
            "LTDRR": 80.0 if org_type == "银行" else None,
            "EARNED_PREMIUM": 4.2e11 if org_type == "保险" else None,
            "COMPENSATE_EXPENSE": 2.1e10 if org_type == "保险" else None,
            "NBV_LIFE": 3.0e10 if org_type == "保险" else None,
            "NBV_RATE": 22.0 if org_type == "保险" else None,
            "JZB": 1.8e11 if org_type == "证券" else None,
            "JZC": 2.6e11 if org_type == "证券" else None,
        }
        out.append(
            FinanceRawRow(
                report_date=datetime(year, month, 30),
                report_name=f"{year}{'年报' if month == 12 else str(month // 3) + '季报'}",
                notice_date=datetime(year, month, 30),
                currency="CNY",
                org_type=org_type,
                values=values,
            )
        )
    return out


class FakeFinanceProvider:
    def __init__(self, org_type: str = "通用", empty: bool = False, fail: bool = False) -> None:
        self.org_type = org_type
        self.empty = empty
        self.fail = fail
        self.calls = 0

    def fetch_main_indicators(self, secucode: str, periods: int = 12) -> List[FinanceRawRow]:
        self.calls += 1
        if self.fail:
            raise ProviderUnavailableError("boom: fake")
        if self.empty:
            return []
        return _rows(self.org_type, periods)

    def close(self) -> None:
        pass


def _inject(client: TestClient, provider: FakeFinanceProvider) -> None:
    from app.service.finance_service import FinanceService

    client.app.state.container.finance_service = FinanceService(provider)  # type: ignore[arg-type]


class TestFinanceApi:
    def test_common_template(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider("通用"))
        r = client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 8})
        assert r.status_code == 200, r.text[:400]
        d = r.json()["data"]
        assert d["meta"]["template"] == "COMMON"
        assert d["meta"]["name"] == "测试股份"
        assert len(d["periods"]) == 8
        assert len(d["charts"]) == 4
        keys = {m["key"] for m in d["metrics"]}
        assert "TOTALOPERATEREVE" in keys and "XSMLL" in keys
        # 报告期升序
        dates = [p["reportDate"] for p in d["periods"]]
        assert dates == sorted(dates)

    def test_bank_template_switches_metrics(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider("银行"))
        d = client.get("/api/v1/stocks/A_SHARE/601398/finance").json()["data"]
        assert d["meta"]["template"] == "BANK"
        keys = {m["key"] for m in d["metrics"]}
        assert {"NONPERLOAN", "BLDKBBL", "NEWCAPITALADER"} <= keys
        assert "XSMLL" not in keys

    def test_insurance_template(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider("保险"))
        d = client.get("/api/v1/stocks/A_SHARE/601318/finance").json()["data"]
        assert d["meta"]["template"] == "INSURANCE"
        assert "EARNED_PREMIUM" in {m["key"] for m in d["metrics"]}

    def test_securities_template(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider("证券"))
        d = client.get("/api/v1/stocks/A_SHARE/600030/finance").json()["data"]
        assert d["meta"]["template"] == "SECURITIES"
        assert "JZB" in {m["key"] for m in d["metrics"]}

    def test_hk_rejected_with_clear_message(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider())
        r = client.get("/api/v1/stocks/HK/00700/finance")
        assert r.status_code == 400
        assert "港股暂不支持" in r.json()["message"]

    def test_invalid_code_rejected(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider())
        assert client.get("/api/v1/stocks/A_SHARE/ABC/finance").status_code in (400, 422)

    def test_periods_bounds(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider())
        assert client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 2}).status_code in (400, 422)
        assert client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 40}).status_code in (400, 422)
        assert client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 99}).status_code in (400, 422)

    def test_all_period_options_served_from_single_upstream_fetch(self, client: TestClient) -> None:
        """首取一次拉满 32 期，之后 8 档期数全部本地切片，不再打上游。"""
        provider = FakeFinanceProvider("通用")
        _inject(client, provider)
        for periods in (4, 8, 12, 16, 20, 24, 28, 32):
            r = client.get("/api/v1/stocks/A_SHARE/600519/finance",
                           params={"periods": periods})
            assert r.status_code == 200, r.text[:300]
            d = r.json()["data"]
            assert len(d["periods"]) == periods
            assert d["meta"]["periods"] == periods
        assert provider.calls == 1, "切换期数不应再访问上游"

    def test_stale_cache_used_when_upstream_fails(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """上游失败时回退本地缓存，既不断流也不反复重试。"""
        from app.service import finance_service

        # 把缓存判为已过期，强制走回源分支；否则会命中新鲜缓存，测不到兜底逻辑
        monkeypatch.setattr(finance_service, "CACHE_TTL_HOURS", -1)
        _inject(client, FakeFinanceProvider("通用"))
        client.get("/api/v1/stocks/A_SHARE/600519/finance",
                   params={"periods": 4, "force": "true"})
        _inject(client, FakeFinanceProvider(fail=True))
        r = client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 8})
        assert r.status_code == 200, r.text[:400]
        d = r.json()["data"]
        assert d["meta"]["fromCache"] is True
        assert len(d["periods"]) == 8
        assert any("上游暂不可用" in w for w in d["meta"]["warnings"])

    def test_cache_hit_avoids_second_fetch(self, client: TestClient) -> None:
        provider = FakeFinanceProvider("通用")
        _inject(client, provider)
        # 先强制回源，得到确定的起点；避免依赖库里是否已有该代码的历史缓存
        client.get("/api/v1/stocks/A_SHARE/600519/finance",
                   params={"periods": 4, "force": "true"})
        assert provider.calls == 1
        d = client.get("/api/v1/stocks/A_SHARE/600519/finance", params={"periods": 4}).json()["data"]
        assert provider.calls == 1, "24 小时内且期数够用应直接命中缓存"
        assert d["meta"]["fromCache"] is True

    def test_force_refresh_bypasses_cache(self, client: TestClient) -> None:
        provider = FakeFinanceProvider("通用")
        _inject(client, provider)
        client.get("/api/v1/stocks/A_SHARE/600519/finance",
                   params={"periods": 4, "force": "true"})
        before = provider.calls
        client.get("/api/v1/stocks/A_SHARE/600519/finance",
                   params={"periods": 4, "force": "true"})
        assert provider.calls == before + 1, "force 必须绕过缓存再取一次"

    def test_empty_data_returns_no_data_error(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider(empty=True))
        r = client.get("/api/v1/stocks/A_SHARE/600519/finance")
        assert r.status_code in (404, 400)
        assert "财务指标" in r.json()["message"]

    def test_provider_failure_maps_to_503(self, client: TestClient) -> None:
        _inject(client, FakeFinanceProvider(fail=True))
        r = client.get("/api/v1/stocks/A_SHARE/600519/finance")
        assert r.status_code in (503, 500)
        assert "暂不可用" in r.json()["message"]
