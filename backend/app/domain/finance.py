"""财报指标模板：把东财 F10 的原始字段整理成「按行业分组的图表 + 指标表」。

模块: domain.finance
作者: WorkBuddy
创建/更新时间: 2026-11-15

设计要点:
    1. **一个数据源、四套模板**。东财 ``RPT_F10_FINANCE_MAINFINADATA`` 自带
       ``ORG_TYPE``（通用 / 银行 / 保险 / 证券），据此切换展示重点：
       银行看资产质量与资本充足，保险看保费与新业务价值，券商看净资本与业务结构，
       其余公司看成长、盈利、偿债与现金流。
    2. **只用实测有值的字段**。本文件里出现的每个 key 都在 2026-11-15 的
       真实返回中确认过存在；某期没有值就是 ``None``，渲染成「—」，绝不补 0。
    3. **金额统一换算成亿元**。上游给的是「元」，直接画图会有 1e11 量级的天文数字，
       统一除以 1e8 并保留 2 位小数；比率类保持百分数原值。
    4. 图表与指标表来自同一份数据，保证「图上看到的」和「表里查到的」一致。

单位约定:
    ``yuan``  → 元，展示时换算成亿元（scale=1e8）
    ``pct``   → 百分数，原样展示
    ``times`` → 倍
    ``days``  → 天
    ``people``→ 人
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence

from app.datasource.finance import FinanceRawRow

YI = Decimal("100000000")


@dataclass(frozen=True)
class MetricDef:
    """一个财务指标的定义。"""

    key: str
    label: str
    unit: str
    precision: int = 2
    hint: str = ""


@dataclass(frozen=True)
class ChartGroup:
    """一张图表：一个主指标组 + 可选的增速/比率副轴。"""

    key: str
    title: str
    kind: str
    bars: Sequence[str]
    lines: Sequence[str] = ()
    note: str = ""


METRICS: Dict[str, MetricDef] = {
    # ---- 规模与成长 ----
    "TOTALOPERATEREVE": MetricDef("TOTALOPERATEREVE", "营业总收入", "yuan"),
    "MLR": MetricDef("MLR", "毛利润", "yuan"),
    "PARENTNETPROFIT": MetricDef("PARENTNETPROFIT", "归母净利润", "yuan"),
    "KCFJCXSYJLR": MetricDef("KCFJCXSYJLR", "扣非归母净利润", "yuan"),
    "TOTALOPERATEREVETZ": MetricDef("TOTALOPERATEREVETZ", "营收同比", "pct"),
    "PARENTNETPROFITTZ": MetricDef("PARENTNETPROFITTZ", "净利同比", "pct"),
    "KCFJCXSYJLRTZ": MetricDef("KCFJCXSYJLRTZ", "扣非净利同比", "pct"),
    "YYZSRGDHBZC": MetricDef("YYZSRGDHBZC", "营收环比", "pct"),
    "NETPROFITRPHBZC": MetricDef("NETPROFITRPHBZC", "净利环比", "pct"),
    # ---- 盈利能力 ----
    "XSMLL": MetricDef("XSMLL", "销售毛利率", "pct"),
    "XSJLL": MetricDef("XSJLL", "销售净利率", "pct"),
    "ROEJQ": MetricDef("ROEJQ", "加权 ROE", "pct"),
    "ROEKCJQ": MetricDef("ROEKCJQ", "扣非 ROE", "pct"),
    "ZZCJLL": MetricDef("ZZCJLL", "总资产净利率", "pct"),
    "ROIC": MetricDef("ROIC", "投入资本回报率", "pct"),
    # ---- 每股 ----
    "EPSJB": MetricDef("EPSJB", "基本每股收益", "yuan_ps"),
    "EPSKCJB": MetricDef("EPSKCJB", "扣非每股收益", "yuan_ps"),
    "BPS": MetricDef("BPS", "每股净资产", "yuan_ps"),
    "MGJYXJJE": MetricDef("MGJYXJJE", "每股经营现金流", "yuan_ps"),
    # ---- 偿债与运营 ----
    "ZCFZL": MetricDef("ZCFZL", "资产负债率", "pct"),
    "LD": MetricDef("LD", "流动比率", "times"),
    "SD": MetricDef("SD", "速动比率", "times"),
    "QYCS": MetricDef("QYCS", "权益乘数", "times"),
    "ZZCZZTS": MetricDef("ZZCZZTS", "总资产周转天数", "days"),
    "CHZZTS": MetricDef("CHZZTS", "存货周转天数", "days"),
    "YSZKZZTS": MetricDef("YSZKZZTS", "应收周转天数", "days"),
    "TOAZZL": MetricDef("TOAZZL", "总资产周转率", "times"),
    # ---- 现金流 ----
    "JYXJLYYSR": MetricDef("JYXJLYYSR", "经营现金流/营收", "pct"),
    "XJLLB": MetricDef("XJLLB", "现金流量比", "pct"),
    # ---- 研发与人均 ----
    "RDEXPEND": MetricDef("RDEXPEND", "研发费用", "yuan"),
    "RDPERSONNEL": MetricDef("RDPERSONNEL", "研发人员", "people", 0),
    "STAFF_NUM": MetricDef("STAFF_NUM", "员工总数", "people", 0),
    "AVG_TOI": MetricDef("AVG_TOI", "人均营收", "yuan"),
    "AVG_NET_PROFIT": MetricDef("AVG_NET_PROFIT", "人均净利润", "yuan"),
    # ---- 银行专属 ----
    "NONPERLOAN": MetricDef("NONPERLOAN", "不良贷款率", "pct"),
    "BLDKBBL": MetricDef("BLDKBBL", "拨备覆盖率", "pct"),
    "NEWCAPITALADER": MetricDef("NEWCAPITALADER", "资本充足率", "pct"),
    "HXYJBCZL": MetricDef("HXYJBCZL", "核心一级资本充足率", "pct"),
    "FIRST_ADEQUACY_RATIO": MetricDef("FIRST_ADEQUACY_RATIO", "一级资本充足率", "pct"),
    "TOTALDEPOSITS": MetricDef("TOTALDEPOSITS", "存款总额", "yuan"),
    "GROSSLOANS": MetricDef("GROSSLOANS", "贷款总额", "yuan"),
    "LTDRR": MetricDef("LTDRR", "存贷比", "pct"),
    # ---- 保险专属 ----
    "EARNED_PREMIUM": MetricDef("EARNED_PREMIUM", "已赚保费", "yuan"),
    "COMPENSATE_EXPENSE": MetricDef("COMPENSATE_EXPENSE", "赔付支出", "yuan"),
    "SURRENDER_RATE_LIFE": MetricDef("SURRENDER_RATE_LIFE", "退保率", "pct"),
    "SOLVENCY_AR": MetricDef("SOLVENCY_AR", "偿付能力充足率", "pct"),
    "NBV_LIFE": MetricDef("NBV_LIFE", "新业务价值", "yuan"),
    "NBV_RATE": MetricDef("NBV_RATE", "新业务价值率", "pct"),
    # ---- 证券专属 ----
    "JZB": MetricDef("JZB", "净资本", "yuan"),
    "JZC": MetricDef("JZC", "净资产", "yuan"),
    "JJYWFXZB": MetricDef("JJYWFXZB", "经纪业务风险资本", "yuan"),
    "ZQZYYWFXZB": MetricDef("ZQZYYWFXZB", "自营业务风险资本", "yuan"),
    "ZQCXYWFXZB": MetricDef("ZQCXYWFXZB", "承销业务风险资本", "yuan"),
    "RZRQYWFXZB": MetricDef("RZRQYWFXZB", "两融业务风险资本", "yuan"),
}

#: 指标表的展示顺序（按业务逻辑分组）
METRIC_ORDER: Sequence[str] = (
    "TOTALOPERATEREVE", "MLR", "PARENTNETPROFIT", "KCFJCXSYJLR",
    "TOTALOPERATEREVETZ", "PARENTNETPROFITTZ", "KCFJCXSYJLRTZ",
    "YYZSRGDHBZC", "NETPROFITRPHBZC",
    "XSMLL", "XSJLL", "ROEJQ", "ROEKCJQ", "ZZCJLL", "ROIC",
    "EPSJB", "EPSKCJB", "BPS", "MGJYXJJE",
    "ZCFZL", "LD", "SD", "QYCS",
    "ZZCZZTS", "CHZZTS", "YSZKZZTS", "TOAZZL",
    "JYXJLYYSR", "XJLLB",
    "NONPERLOAN", "BLDKBBL", "NEWCAPITALADER", "HXYJBCZL", "FIRST_ADEQUACY_RATIO",
    "TOTALDEPOSITS", "GROSSLOANS", "LTDRR",
    "EARNED_PREMIUM", "COMPENSATE_EXPENSE", "SURRENDER_RATE_LIFE", "SOLVENCY_AR",
    "NBV_LIFE", "NBV_RATE",
    "JZB", "JZC", "JJYWFXZB", "ZQZYYWFXZB", "ZQCXYWFXZB", "RZRQYWFXZB",
    "RDEXPEND", "RDPERSONNEL", "STAFF_NUM", "AVG_TOI", "AVG_NET_PROFIT",
)

#: 行业模板：key -> (展示名, 图表组, 指标表要展示的字段)
TEMPLATES: Dict[str, Dict[str, Any]] = {
    "COMMON": {
        "label": "通用工商企业",
        "focus": "成长性、盈利能力、偿债与现金流",
        "charts": (
            ChartGroup("growth", "营收与归母净利润（亿元，副轴为同比）", "bar_line",
                       ("TOTALOPERATEREVE", "PARENTNETPROFIT"),
                       ("TOTALOPERATEREVETZ", "PARENTNETPROFITTZ"),
                       "柱子是规模，折线是同比增速：看「增长是否在放缓」。"),
            ChartGroup("profit", "盈利能力（%）", "line",
                       (), ("XSMLL", "XSJLL", "ROEJQ"),
                       "毛利率看产品竞争力，净利率看费用与税负，ROE 看股东回报效率。"),
            ChartGroup("solvency", "偿债与运营", "line",
                       (), ("ZCFZL", "LD", "ZZCZZTS"),
                       "资产负债率与流动比率反映偿债压力，周转天数反映经营效率。"),
            ChartGroup("cash", "每股指标与现金流（元）", "bar",
                       ("EPSJB", "MGJYXJJE", "BPS"), (),
                       "每股经营现金流长期低于每股收益，说明利润含金量偏低。"),
        ),
        "metrics": METRIC_ORDER[:29],
    },
    "BANK": {
        "label": "银行",
        "focus": "资产质量、资本充足率与存贷结构",
        "charts": (
            ChartGroup("growth", "营收与归母净利润（亿元，副轴为同比）", "bar_line",
                       ("TOTALOPERATEREVE", "PARENTNETPROFIT"),
                       ("TOTALOPERATEREVETZ", "PARENTNETPROFITTZ"),
                       "银行利润受拨备计提影响大，看趋势不要只看单期。"),
            ChartGroup("quality", "资产质量（%）", "line",
                       (), ("NONPERLOAN", "BLDKBBL"),
                       "不良率上升 + 拨备覆盖率下降，是资产质量恶化的组合信号。"),
            ChartGroup("capital", "资本充足率（%）", "line",
                       (), ("NEWCAPITALADER", "HXYJBCZL", "FIRST_ADEQUACY_RATIO"),
                       "资本充足率决定放贷空间与分红能力，核心一级是最硬的约束。"),
            ChartGroup("deposit", "存贷结构（亿元，副轴为存贷比 %）", "bar_line",
                       ("TOTALDEPOSITS", "GROSSLOANS"), ("LTDRR",),
                       "存贷比过高意味着可用资金偏紧。"),
        ),
        "metrics": ("TOTALOPERATEREVE", "PARENTNETPROFIT", "TOTALOPERATEREVETZ",
                    "PARENTNETPROFITTZ", "ROEJQ", "ZZCJLL", "XSJLL",
                    "NONPERLOAN", "BLDKBBL", "NEWCAPITALADER", "HXYJBCZL",
                    "FIRST_ADEQUACY_RATIO", "TOTALDEPOSITS", "GROSSLOANS", "LTDRR"),
    },
    "INSURANCE": {
        "label": "保险",
        "focus": "保费规模、赔付与价值指标",
        "charts": (
            ChartGroup("growth", "营收与归母净利润（亿元，副轴为同比）", "bar_line",
                       ("TOTALOPERATEREVE", "PARENTNETPROFIT"),
                       ("TOTALOPERATEREVETZ", "PARENTNETPROFITTZ"), ""),
            ChartGroup("premium", "已赚保费与赔付支出（亿元）", "bar",
                       ("EARNED_PREMIUM", "COMPENSATE_EXPENSE"), (),
                       "赔付支出相对已赚保费上升，往往意味着承保端承压。"),
            ChartGroup("value", "新业务价值（亿元）与新业务价值率（%）", "bar_line",
                       ("NBV_LIFE",), ("NBV_RATE",),
                       "新业务价值是寿险公司最核心的成长指标。"),
            ChartGroup("profit", "盈利能力与偿付能力（%）", "line",
                       (), ("ROEJQ", "XSJLL", "SOLVENCY_AR", "SURRENDER_RATE_LIFE"),
                       "偿付能力充足率是监管红线指标。"),
        ),
        "metrics": ("TOTALOPERATEREVE", "PARENTNETPROFIT", "TOTALOPERATEREVETZ",
                    "PARENTNETPROFITTZ", "EARNED_PREMIUM", "COMPENSATE_EXPENSE",
                    "NBV_LIFE", "NBV_RATE", "ROEJQ", "XSJLL",
                    "SOLVENCY_AR", "SURRENDER_RATE_LIFE"),
    },
    "SECURITIES": {
        "label": "证券",
        "focus": "净资本与业务结构",
        "charts": (
            ChartGroup("growth", "营收与归母净利润（亿元，副轴为同比）", "bar_line",
                       ("TOTALOPERATEREVE", "PARENTNETPROFIT"),
                       ("TOTALOPERATEREVETZ", "PARENTNETPROFITTZ"), ""),
            ChartGroup("capital", "净资本与净资产（亿元）", "bar",
                       ("JZB", "JZC"), (),
                       "净资本是券商业务规模与风险承受能力的硬约束。"),
            ChartGroup("per_share", "每股指标与现金流（元）", "bar",
                       ("EPSJB", "MGJYXJJE", "BPS"), (),
                       "每股经营现金流长期低于每股收益，说明利润含金量偏低。"),
            ChartGroup("profit", "盈利能力与杠杆（%）", "line",
                       (), ("ROEJQ", "XSJLL", "ZCFZL"),
                       "券商 ROE 与市场成交活跃度高度相关。"),
        ),
        "metrics": ("TOTALOPERATEREVE", "PARENTNETPROFIT", "TOTALOPERATEREVETZ",
                    "PARENTNETPROFITTZ", "JZB", "JZC", "EPSJB", "BPS", "MGJYXJJE",
                    "ROEJQ", "XSJLL", "ZCFZL"),
    },
}

#: 上游 ORG_TYPE -> 模板 key
ORG_TYPE_TO_TEMPLATE = {
    "银行": "BANK",
    "保险": "INSURANCE",
    "证券": "SECURITIES",
}

#: 单位换算与后缀
UNIT_SUFFIX = {
    "yuan": "亿元", "pct": "%", "times": "倍", "days": "天", "people": "人", "yuan_ps": "元",
}


def _num(value: Any) -> Optional[Decimal]:
    """上游数值转 Decimal；非数值或空值一律 None（绝不补 0）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    return None


def _format(value: Optional[Decimal], unit: str, precision: int) -> Optional[str]:
    if value is None:
        return None
    if unit == "yuan":
        value = value / YI
    return str(value.quantize(Decimal(10) ** -precision))


def build_finance_view(rows: Sequence[FinanceRawRow], template_key: str) -> Dict[str, Any]:
    """把原始记录整理成前端可直接渲染的结构。

    Args:
        rows: 按报告期倒序的原始记录。
        template_key: ``COMMON`` / ``BANK`` / ``INSURANCE`` / ``SECURITIES``。

    Returns:
        含 ``periods`` / ``charts`` / ``metrics`` 的字典；``rows`` 为空时返回空结构。
    """
    template = TEMPLATES.get(template_key, TEMPLATES["COMMON"])
    if not rows:
        return {"periods": [], "charts": [], "metrics": []}

    # 图表与指标表统一用升序（时间从左到右）。
    # 这里**不依赖调用方顺序**：上游虽然按报告期倒序返回，但缓存、测试、
    # 将来换数据源都可能改变顺序，内部排序一次最省心。
    asc = sorted(rows, key=lambda r: r.report_date)

    periods = [
        {
            "reportDate": r.report_date.date().isoformat(),
            "reportName": r.report_name,
            "noticeDate": r.notice_date.date().isoformat() if r.notice_date else None,
        }
        for r in asc
    ]

    def series_for(key: str) -> Dict[str, Any]:
        meta = METRICS[key]
        return {
            "key": key,
            "label": meta.label,
            "unit": meta.unit,
            "unitLabel": UNIT_SUFFIX.get(meta.unit, ""),
            "values": [
                _format(_num(r.values.get(key)), meta.unit, meta.precision) for r in asc
            ],
        }

    charts = []
    for group in template["charts"]:
        bars = [series_for(k) for k in group.bars if k in METRICS]
        lines = [series_for(k) for k in group.lines if k in METRICS]
        # 整组都没有任何数值时跳过，避免出现空白图表
        if not any(any(v is not None for v in s["values"]) for s in bars + lines):
            continue
        charts.append({
            "key": group.key,
            "title": group.title,
            "kind": group.kind,
            "note": group.note,
            "bars": bars,
            "lines": lines,
        })

    metrics = []
    for key in template["metrics"]:
        if key not in METRICS:
            continue
        meta = METRICS[key]
        # 与 periods / charts 统一用**升序**（旧 → 新），
        # 前端表格与图表因此共用同一套列顺序，不会错位
        values = [_format(_num(r.values.get(key)), meta.unit, meta.precision) for r in asc]
        if all(v is None for v in values):
            continue
        metrics.append({
            "key": key,
            "label": meta.label,
            "unit": meta.unit,
            "unitLabel": UNIT_SUFFIX.get(meta.unit, ""),
            "values": values,
        })

    return {"periods": periods, "charts": charts, "metrics": metrics}


def resolve_template(org_type: str) -> str:
    """按上游 ORG_TYPE 选模板；未知类型回落到通用模板。"""
    return ORG_TYPE_TO_TEMPLATE.get(org_type, "COMMON")
