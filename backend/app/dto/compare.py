"""基金对比 DTO。精度约定沿用项目惯例：金额/比率以字符串下发。"""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

MAX_COMPARE_FUNDS = 4
MIN_COMPARE_FUNDS = 2

COMPARE_DISCLAIMER = (
    "对比走势以共同可比起点归一化为累计收益率（0% 起点），计价用复权净值模拟红利再投资，"
    "未计申赎费、税费与滑点；共同起点取最晚成立基金的净值起始日。"
    "夏普比率按 1.5% 无风险利率假设估算，年化波动率按 244 个交易日折算。"
    "历史业绩不代表未来，不构成投资建议。投资有风险，决策需谨慎。"
)


class FundCompareQuery(BaseModel):
    """对比请求。"""

    codes: List[str] = Field(min_length=MIN_COMPARE_FUNDS, max_length=MAX_COMPARE_FUNDS)
    years: Optional[int] = Field(default=3, ge=1, le=10, description="近 N 年（与 start/end 二选一）")
    start: Optional[date] = None
    end: Optional[date] = None
    benchmark: Literal["HS300", "CSI500", "GEM", "NONE"] = "HS300"

    @field_validator("codes")
    @classmethod
    def _check_codes(cls, v: List[str]) -> List[str]:
        for code in v:
            if not code.isdigit() or len(code) != 6:
                raise ValueError(f"基金代码必须是 6 位数字：{code!r}")
        if len(set(v)) != len(v):
            raise ValueError("对比基金不能重复")
        return v

    @model_validator(mode="after")
    def _check_range(self) -> "FundCompareQuery":
        if self.start and self.end:
            if self.start >= self.end:
                raise ValueError("起始日期必须早于结束日期")
            if (self.end - self.start).days > 20 * 366:
                raise ValueError("对比区间不得超过 20 年")
        return self


class ComparePoint(BaseModel):
    date: str
    value: str


class CompareSeries(BaseModel):
    code: str
    name: str
    category: str = ""
    color: str
    points: List[ComparePoint]
    isBenchmark: bool = False


class CompareMetricDto(BaseModel):
    code: str
    name: str
    totalReturn: str
    annualized: Optional[str] = None
    maxDrawdown: str
    volatility: Optional[str] = None
    sharpe: Optional[str] = None
    positiveDays: Optional[str] = None
    stage: Dict[str, Optional[str]] = Field(default_factory=dict)


class CompareMeta(BaseModel):
    start: str
    end: str
    requestedStart: str
    commonDays: int
    navField: str = "adjusted_nav"
    benchmark: str = "NONE"
    riskFreeRate: str = "0.015"
    warnings: List[str] = Field(default_factory=list)
    normalization: str = "以共同可比起点归一化为累计收益率（0% 起点）"


class FundCompareData(BaseModel):
    meta: CompareMeta
    series: List[CompareSeries]
    metrics: List[CompareMetricDto]
    correlation: Dict[str, List[Optional[str]]]
    disclaimer: str = Field(default=COMPARE_DISCLAIMER)
