"""财报数据 DTO。数值一律字符串下发，缺失为 None（前端渲染成「—」）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

#: 页面开放的报告期数档位。回源时一次取满 32 期，其余档位全部从本地库切片，
#: 切换档位不再访问上游，降低被限频 / 封 IP 的概率。
FINANCE_PERIOD_OPTIONS = (4, 8, 12, 16, 20, 24, 28, 32)
MAX_FINANCE_PERIODS = FINANCE_PERIOD_OPTIONS[-1]

FINANCE_DISCLAIMER = (
    "财务数据来自东方财富 F10「主要财务指标」，按报告期原样展示，未做任何换算以外的加工；"
    "金额统一换算为亿元（保留 2 位小数），比率为百分数原值。"
    "报告期为累计口径（如三季报是 1-9 月累计），同比为与上年同期比较；"
    "缺失字段显示「—」，不以 0 代替。财报存在追溯调整与会计估计变更，"
    "跨期比较请以同一报告期口径为准。数据仅供参考，不构成投资建议。"
)


class FinanceQuery(BaseModel):
    """财报查询参数。"""

    market: str = Field(default="SH", description="SH / SZ / BJ；港股暂不支持")
    periods: int = Field(
        default=12, ge=FINANCE_PERIOD_OPTIONS[0], le=MAX_FINANCE_PERIODS,
        description="取最近多少期；页面档位 4/8/12/16/20/24/28/32",
    )
    force: bool = Field(default=False, description="忽略缓存强制回源")


class FinancePeriod(BaseModel):
    reportDate: str
    reportName: str
    noticeDate: Optional[str] = None


class FinanceSeries(BaseModel):
    key: str
    label: str
    unit: str
    unitLabel: str = ""
    values: List[Optional[str]]


class FinanceChart(BaseModel):
    key: str
    title: str
    kind: str = Field(description="bar_line / line / bar")
    note: str = ""
    bars: List[FinanceSeries] = Field(default_factory=list)
    lines: List[FinanceSeries] = Field(default_factory=list)


class FinanceMetricRow(BaseModel):
    key: str
    label: str
    unit: str
    unitLabel: str = ""
    values: List[Optional[str]]


class FinanceMeta(BaseModel):
    code: str
    name: str
    market: str
    secucode: Optional[str] = None
    orgType: str = ""
    template: str = "COMMON"
    templateLabel: str = ""
    focus: str = ""
    periods: int = 0
    latestReport: str = ""
    latestNoticeDate: Optional[str] = None
    source: str = "eastmoney:F10:RPT_F10_FINANCE_MAINFINADATA"
    updatedAt: str = ""
    fromCache: bool = False
    warnings: List[str] = Field(default_factory=list)


class FinanceViewData(BaseModel):
    meta: FinanceMeta
    periods: List[FinancePeriod]
    charts: List[FinanceChart]
    metrics: List[FinanceMetricRow]
    disclaimer: str = Field(default=FINANCE_DISCLAIMER)


class FinanceCachePayload(BaseModel):
    """缓存内容：原始行（用于换模板时可复用）+ 取数期数。"""

    periods: int
    orgType: str
    rows: List[Dict[str, Any]]
