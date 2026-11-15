"""财报指标模板单测（纯函数，不联网）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.datasource.finance import FinanceRawRow, build_secucode, parse_row
from app.domain.finance import (
    METRICS,
    TEMPLATES,
    build_finance_view,
    resolve_template,
)


def _row(report: str, name: str, org: str = "通用", **values) -> FinanceRawRow:
    return FinanceRawRow(
        report_date=datetime.strptime(report, "%Y-%m-%d"),
        report_name=name,
        notice_date=datetime.strptime("2026-10-31", "%Y-%m-%d"),
        currency="CNY",
        org_type=org,
        values=values,
    )


ROWS = [
    _row("2026-09-30", "2026三季报", TOTALOPERATEREVE=133283652508.95,
         PARENTNETPROFIT=64467425981.95, XSMLL=89.581, ROEJQ=24.47,
         TOTALOPERATEREVETZ=1.8179, EPSJB=51.53, MGJYXJJE=67.24, BPS=216.95,
         ZCFZL=11.90, LD=7.1866, ZZCZZTS=400.5),
    _row("2026-06-30", "2026中报", TOTALOPERATEREVE=92278000000.0,
         PARENTNETPROFIT=44517000000.0, XSMLL=90.1, ROEJQ=17.0,
         TOTALOPERATEREVETZ=2.1, EPSJB=35.5, MGJYXJJE=40.0, BPS=210.0,
         ZCFZL=12.5, LD=6.8, ZZCZZTS=410.0),
]


class TestSecucode:
    def test_build(self) -> None:
        assert build_secucode("SH", "600519") == "600519.SH"
        assert build_secucode("SZ", "000002") == "000002.SZ"
        assert build_secucode("BJ", "832000") == "832000.BJ"
        assert build_secucode("HK", "00700") is None

    def test_infer_from_code(self) -> None:
        assert build_secucode("A_SHARE", "600519") == "600519.SH"
        assert build_secucode("A_SHARE", "300750") == "300750.SZ"
        assert build_secucode("A_SHARE", "832000") == "832000.BJ"


class TestParseRow:
    def test_parse_keeps_raw_values(self) -> None:
        raw = {
            "REPORT_DATE": "2026-09-30 00:00:00",
            "REPORT_DATE_NAME": "2026三季报",
            "NOTICE_DATE": "2026-10-31 00:00:00",
            "CURRENCY": "CNY",
            "ORG_TYPE": "银行",
            "TOTALOPERATEREVE": 695947000000,
            "NONPERLOAN": 1.29,
        }
        row = parse_row(raw)
        assert row.report_name == "2026三季报"
        assert row.org_type == "银行"
        assert row.notice_date is not None and row.notice_date.year == 2026
        # 原样保留，不在数据源层做任何换算
        assert row.values["TOTALOPERATEREVE"] == 695947000000

    def test_missing_report_date_rejected(self) -> None:
        try:
            parse_row({"REPORT_DATE_NAME": "2026三季报"})
        except ValueError as exc:
            assert "REPORT_DATE" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("缺少 REPORT_DATE 时应抛 ValueError")


class TestTemplateRouting:
    def test_org_type_mapping(self) -> None:
        assert resolve_template("银行") == "BANK"
        assert resolve_template("保险") == "INSURANCE"
        assert resolve_template("证券") == "SECURITIES"
        assert resolve_template("通用") == "COMMON"
        assert resolve_template("未知类型") == "COMMON"

    def test_every_template_uses_known_metric_keys(self) -> None:
        # 防止模板里写了拼错的字段名（拼错会被静默过滤掉，图上什么都不显示）
        for key, tpl in TEMPLATES.items():
            keys = set(tpl["metrics"])
            for group in tpl["charts"]:
                keys |= set(group.bars) | set(group.lines)
            unknown = keys - set(METRICS)
            assert not unknown, f"{key} 模板引用了未定义的指标：{unknown}"


class TestBuildView:
    def test_money_converted_to_yi_and_sorted_ascending(self) -> None:
        view = build_finance_view(ROWS, "COMMON")
        assert [p["reportName"] for p in view["periods"]] == ["2026中报", "2026三季报"]
        revenue = next(m for m in view["metrics"] if m["key"] == "TOTALOPERATEREVE")
        # 元 -> 亿元，保留 2 位；升序（旧 -> 新）
        assert revenue["values"] == ["922.78", "1332.84"]
        assert revenue["unitLabel"] == "亿元"

    def test_charts_have_aligned_lengths(self) -> None:
        view = build_finance_view(ROWS, "COMMON")
        assert view["charts"], "通用模板应生成图表"
        for c in view["charts"]:
            for s in c["bars"] + c["lines"]:
                assert len(s["values"]) == len(view["periods"])

    def test_missing_metric_is_none_not_zero(self) -> None:
        rows = [_row("2026-09-30", "2026三季报", TOTALOPERATEREVE=1e9, MLR=None)]
        view = build_finance_view(rows, "COMMON")
        revenue = next(m for m in view["metrics"] if m["key"] == "TOTALOPERATEREVE")
        assert revenue["values"] == ["10.00"]
        # MLR 全为空，应被整行过滤（不展示空指标）
        assert all(m["key"] != "MLR" for m in view["metrics"])

    def test_partial_null_kept_as_none(self) -> None:
        rows = [
            _row("2026-06-30", "2026中报", ROEJQ=None, XSMLL=90.0),
            _row("2026-09-30", "2026三季报", ROEJQ=24.47, XSMLL=89.58),
        ]
        view = build_finance_view(rows, "COMMON")
        roe = next(m for m in view["metrics"] if m["key"] == "ROEJQ")
        assert roe["values"] == [None, "24.47"]

    def test_bank_template_uses_bank_metrics(self) -> None:
        rows = [
            _row("2026-09-30", "2026三季报", org="银行",
                 TOTALOPERATEREVE=695947000000, NONPERLOAN=1.29,
                 BLDKBBL=211.64, NEWCAPITALADER=18.5,
                 TOTALDEPOSITS=3.5e13, GROSSLOANS=2.8e13, LTDRR=80.0),
        ]
        view = build_finance_view(rows, "BANK")
        keys = {m["key"] for m in view["metrics"]}
        assert {"NONPERLOAN", "BLDKBBL", "NEWCAPITALADER"} <= keys
        assert "XSMLL" not in keys, "银行模板不应展示毛利率（金融企业无此口径）"
        chart_keys = {c["key"] for c in view["charts"]}
        assert {"quality", "capital", "deposit"} <= chart_keys

    def test_empty_rows_returns_empty_view(self) -> None:
        view = build_finance_view([], "COMMON")
        assert view == {"periods": [], "charts": [], "metrics": []}

    def test_scale_precision(self) -> None:
        # 亿元换算保留 2 位，不四舍五入到整数
        rows = [_row("2026-09-30", "2026三季报", TOTALOPERATEREVE=133283652508.95)]
        view = build_finance_view(rows, "COMMON")
        revenue = next(m for m in view["metrics"] if m["key"] == "TOTALOPERATEREVE")
        assert revenue["values"] == ["1332.84"]
        assert Decimal(revenue["values"][0]) == Decimal("1332.84")
