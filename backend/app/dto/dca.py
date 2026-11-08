"""模拟定投 DTO。

精度约定沿用项目惯例：所有金额、比率以字符串下发，前端用 decimal.js 解析。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.domain.dca import FREQUENCIES, MA_WINDOWS, STRATEGIES

MAX_PLANS = 8
MAX_RANGE_YEARS = 20

DCA_DISCLAIMER = (
    "本回测按复权净值模拟红利再投资，未计申购费、赎回费、税费与滑点，"
    "也不含止盈卖出。历史回测结果依赖所选区间，换一个起止日期结论常会反转，"
    "不构成对未来收益的预测或承诺，也不构成投资建议。投资有风险，决策需谨慎。"
)


class DcaPlanDto(BaseModel):
    """一个定投方案。"""

    id: str = Field(min_length=1, max_length=40)
    label: str = Field(default="", max_length=80)
    frequency: Literal["DAILY", "WEEKLY", "BIWEEKLY", "MONTHLY", "LUMP_SUM"]
    strategy: Literal["FIXED", "MA_INDEX", "MA_NAV", "DRAWDOWN"] = "FIXED"
    baseAmount: Decimal = Field(gt=0, le=Decimal("10000000"))
    weekday: int = Field(default=0, ge=0, le=4, description="0=周一 ... 4=周五")
    dayOfMonth: int = Field(default=1, ge=1, le=28)
    indexCode: str = Field(default="HS300")
    maWindow: int = Field(default=250)
    intensity: Decimal = Field(default=Decimal("1.0"), ge=Decimal("0.5"), le=Decimal("1.5"))
    dividendMode: Literal["REINVEST", "CASH"] = Field(
        default="REINVEST", description="REINVEST 红利再投资 / CASH 现金分红"
    )

    @field_validator("baseAmount", "intensity", mode="before")
    @classmethod
    def _to_decimal(cls, v: object) -> Decimal:
        return v if isinstance(v, Decimal) else Decimal(str(v))


class DcaBacktestQuery(BaseModel):
    """回测请求。"""

    start: date
    end: date
    plans: List[DcaPlanDto] = Field(min_length=1, max_length=MAX_PLANS)
    robust: bool = Field(default=True, description="是否做多起点稳健性检验")

    @model_validator(mode="after")
    def _check(self) -> "DcaBacktestQuery":
        if self.start >= self.end:
            raise ValueError("起始日期必须早于结束日期")
        if (self.end - self.start).days > MAX_RANGE_YEARS * 366:
            raise ValueError(f"查询区间不得超过 {MAX_RANGE_YEARS} 年")
        ids = [p.id for p in self.plans]
        if len(set(ids)) != len(ids):
            raise ValueError("方案 id 不能重复")
        for p in self.plans:
            if p.frequency not in FREQUENCIES:
                raise ValueError(f"不支持的频率：{p.frequency}")
            if p.strategy not in STRATEGIES:
                raise ValueError(f"不支持的策略：{p.strategy}")
            if p.maWindow not in MA_WINDOWS and p.strategy != "FIXED":
                raise ValueError("均线周期只支持 180 / 250 / 500 日")
            if p.indexCode not in ("HS300", "CSI500", "GEM") and p.strategy == "MA_INDEX":
                raise ValueError("参考指数只支持 HS300 / CSI500 / GEM")
        return self


class DcaCurvePoint(BaseModel):
    date: str
    invested: str
    value: str


class DcaPlanResult(BaseModel):
    """单方案结果。"""

    id: str
    label: str
    frequency: str
    strategy: str
    invested: str
    finalValue: str
    profit: str
    returnRate: str
    annualized: Optional[str] = None
    maxDrawdown: str
    contributions: int
    avgAmount: str
    minAmount: str
    maxAmount: str
    dividendCash: str = "0"
    curve: List[DcaCurvePoint] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class DcaRobustResult(BaseModel):
    windows: int
    avgReturnRate: str
    bestRate: str
    worstRate: str
    winRateVsFixed: Optional[str] = None


class CashBenchmark(BaseModel):
    """机会成本基准：同样扣款放进固定年化现金账户的期末值（假设值，非真实货基）。"""

    annualRate: str
    invested: str
    finalValue: str
    profit: str
    returnRate: str
    note: str = "按固定年化复利假设计算，不是任何真实货币基金或债券产品的收益"


class AssetState(BaseModel):
    """描述性状态量，替代会误导的「高估 / 低估」结论。

    全部是客观状态，不含贵贱判断；趋势型资产的价格分位不代表估值。
    """

    latestNav: Optional[str] = None
    currentDrawdown: Optional[str] = Field(default=None, description="距历史高点的回撤（%）")
    aboveMa250: Optional[str] = Field(default=None, description="相对 250 日均线偏离（%）")
    return1y: Optional[str] = None
    return3y: Optional[str] = None
    volatility1y: Optional[str] = Field(default=None, description="近一年年化波动率（%）")
    trendLike: bool = Field(default=False, description="长期站在均线之上且近三年为正")
    hint: str = ""


class DcaMeta(BaseModel):
    start: str
    end: str
    tradeDays: int
    navField: str = "adjusted_nav"
    navSource: str
    indexSource: str
    indexCodes: List[str] = Field(default_factory=list)
    cashRate: str = "0.015"
    scheduleRule: str = (
        "扣款日遇非交易日顺延至下一交易日；顺延后与下一期重合只扣一次；"
        "起始日不扣款（参照支付宝《基金定投协议》）"
    )
    rateRule: str = (
        "慧定投式扣款率：T-1 日参考价相对 N 日均线的偏离 + 近 10 日振幅，"
        "扣款率 60%~210%；档位按公开资料还原，非支付宝当前官方口径"
    )
    warnings: List[str] = Field(default_factory=list)


class DcaComparison(BaseModel):
    bestPlanId: Optional[str] = None
    note: str = ""
    disclaimer: str = Field(default=DCA_DISCLAIMER)


class DcaBacktestData(BaseModel):
    fund: Dict[str, str]
    meta: DcaMeta
    plans: List[DcaPlanResult]
    robust: Dict[str, DcaRobustResult] = Field(default_factory=dict)
    benchmark: Optional[CashBenchmark] = None
    assetState: Optional[AssetState] = None
    comparison: DcaComparison
    disclaimer: str = Field(default=DCA_DISCLAIMER)
