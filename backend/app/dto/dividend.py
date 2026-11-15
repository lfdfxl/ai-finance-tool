"""股息率 / 股债利差 DTO。数值一律字符串下发，缺失为 None。"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

TREASURY_TENORS = ("2Y", "5Y", "10Y", "30Y")

DIVIDEND_DISCLAIMER = (
    "股息率＝滚动 12 个月每股**税前**现金分红 ÷ 当日**不复权**收盘价，"
    "只统计已实施（已除息）的现金分红，送转股不计入；实际到手需按持股期限扣税。"
    "国债收益率取自东方财富「中美国债收益率」（中国 2/5/10/30 年期），"
    "SHIBOR 取自东方财富「上海银行同业拆借市场」口径；两者均为**市场利率**，"
    "不是央行政策利率。股债利差＝股息率 − 同期限国债收益率，单位百分点。"
    "该数据源未提供中国 1 年期、3 年期与 7 年期国债收益率，因此不展示，也不做插值。"
    "历史数据不代表未来，不构成投资建议。"
)


class DividendQuery(BaseModel):
    """股息率查询参数。"""

    market: str = Field(default="A_SHARE", description="A_SHARE / HK（港股暂不支持）")
    years: int = Field(default=3, ge=1, le=10, description="回看年数")
    tenor: Literal["2Y", "5Y", "10Y", "30Y"] = Field(
        default="10Y", description="用来算利差的国债期限"
    )


class SeriesPoint(BaseModel):
    date: str
    value: Optional[str] = None


class RateLine(BaseModel):
    key: str
    label: str
    unit: str = "%"
    points: List[SeriesPoint] = Field(default_factory=list)


class DividendMeta(BaseModel):
    code: str
    name: str
    market: str
    start: str
    end: str
    tradeDays: int
    tenor: str
    tenorLabel: str
    exDividendCount: int = 0
    latestExDate: Optional[str] = None
    ttmDividendPerShare: Optional[str] = None
    priceSource: str = Field(default="", description="本次股价实际使用的数据源（轮询）")
    sources: Dict[str, str] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)


class DividendSnapshot(BaseModel):
    """最新一日的快照。"""

    date: Optional[str] = None
    dividendYield: Optional[str] = None
    price: Optional[str] = None
    treasury: Optional[str] = None
    treasuryTenor: str = "10Y"
    spread: Optional[str] = None
    yieldPercentile: Optional[str] = None
    spreadPercentile: Optional[str] = None
    shiborOn: Optional[str] = None
    shibor1W: Optional[str] = None


class DividendSummary(BaseModel):
    """区间统计。"""

    yieldAverage: Optional[str] = None
    yieldMin: Optional[str] = None
    yieldMax: Optional[str] = None
    spreadAverage: Optional[str] = None
    spreadMin: Optional[str] = None
    spreadMax: Optional[str] = None


class DividendData(BaseModel):
    meta: DividendMeta
    price: RateLine
    dividendYield: RateLine
    rates: List[RateLine]
    spread: RateLine
    snapshot: DividendSnapshot
    summary: DividendSummary
    disclaimer: str = Field(default=DIVIDEND_DISCLAIMER)
