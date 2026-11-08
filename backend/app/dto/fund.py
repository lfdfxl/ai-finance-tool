"""基金模块 DTO。

用途: 定义 GET /api/v1/funds/search 与 GET /api/v1/funds/{code}/nav-chart
      的入参与出参。
模块: dto.fund
作者: WorkBuddy
创建/更新时间: 2026-11-08
依赖: pydantic

精度约定:
    与 ``dto.chart`` 一致，所有净值/分位值一律以**字符串**下发，
    前端用 decimal.js 解析，避免 JSON number 的 IEEE754 精度损失。

口径约定（重要）:
    基金**没有** PE / PB。所谓「高估低估」在行业里指的是所跟踪**指数**的
    PE/PB 历史分位，主动基金并没有可靠估值锚。本模块提供的三条水平线是
    「净值在所选区间内的历史位置分位」（P80 / P50 / P20），属于**价格位置**
    而不是基本面估值，字段命名一律避开 valuation / 低估 / 高估 的强断言，
    并通过 ``position.note`` 与 ``disclaimer`` 在前端强制说明。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: 单次查询最大跨度（年）
MAX_RANGE_YEARS = 20
#: 单次返回最大数据点数
MAX_POINTS = 6000

#: 净值口径（前端指标按钮的值，必须与 frontend/assets/fund/constants.js 一致）
NAV_CUMULATIVE = "CUMULATIVE"
NAV_UNIT = "UNIT"
NAV_ADJUSTED = "ADJUSTED"

#: 位置区间标签用的中文文案（红绿灯）
ZONE_LABEL = {
    "LOW": "历史偏低位置",
    "MID": "历史中等位置",
    "HIGH": "历史偏高位置",
    "UNKNOWN": "样本不足",
}

FUND_DISCLAIMER = (
    "本图的三条水平线是净值在所选区间内的历史分位（P80/P50/P20），"
    "反映的是价格相对自身历史的位置，不是基本面估值，也不能判断基金贵贱。"
    "指数基金的真实估值应看其跟踪指数的 PE/PB 分位；主动基金没有可靠估值锚。"
    "基金过往业绩不代表未来，本工具不构成投资建议。"
)


class FundSearchQuery(BaseModel):
    """基金搜索参数。

    Attributes:
        q: 关键字，支持空格分词做多词 AND 匹配。
        limit: 候选数量上限。
        category: 分类 key（ALL 表示全部分类），取值见 app.domain.fund_category。
    """

    q: str = Field(min_length=1, max_length=30, description="关键字：代码 / 名称 / 拼音")
    limit: int = Field(default=10, ge=1, le=20, description="候选数量上限")
    category: str = Field(default="ALL", max_length=32, description="分类 key，ALL 为全部")

    @field_validator("q", mode="before")
    @classmethod
    def _strip(cls, v: object) -> str:
        return str(v).strip()

    @field_validator("category", mode="before")
    @classmethod
    def _norm_category(cls, v: object) -> str:
        return str(v or "ALL").strip() or "ALL"


class FundNavChartQuery(BaseModel):
    """基金净值走势查询参数。"""

    model_config = ConfigDict(use_enum_values=True)

    start: date = Field(description="起始日期 YYYY-MM-DD")
    end: date = Field(description="结束日期 YYYY-MM-DD")
    navType: Literal["CUMULATIVE", "UNIT", "ADJUSTED"] = Field(
        default=NAV_CUMULATIVE, description="当前选中的净值口径"
    )
    highPercentile: Decimal = Field(default=Decimal("0.8"), ge=Decimal("0.5"), le=Decimal("1"))
    lowPercentile: Decimal = Field(default=Decimal("0.2"), ge=Decimal("0"), le=Decimal("0.5"))

    @field_validator("highPercentile", "lowPercentile", mode="before")
    @classmethod
    def _to_decimal(cls, v: object) -> Decimal:
        if isinstance(v, Decimal):
            return v
        return Decimal(str(v))

    @model_validator(mode="after")
    def _check_range(self) -> "FundNavChartQuery":
        if self.start > self.end:
            raise ValueError("起始日期不能晚于结束日期")
        if (self.end - self.start).days > MAX_RANGE_YEARS * 366:
            raise ValueError(f"查询区间不得超过 {MAX_RANGE_YEARS} 年")
        if self.lowPercentile >= self.highPercentile:
            raise ValueError("低分位必须小于高分位")
        return self

    @property
    def start_dt(self) -> datetime:
        return datetime(self.start.year, self.start.month, self.start.day)

    @property
    def end_dt(self) -> datetime:
        return datetime(self.end.year, self.end.month, self.end.day)


class FundSearchHistoryCreate(BaseModel):
    """记录一次基金搜索。"""

    clientId: str = Field(min_length=1, max_length=64, description="匿名客户端 ID")
    code: str = Field(min_length=6, max_length=6, description="6 位基金代码")
    name: str = Field(min_length=1, max_length=128, description="基金简称")
    category: str = Field(default="", max_length=64)


class FundSearchHistoryItem(BaseModel):
    """一条基金搜索历史。"""

    code: str
    name: str
    category: str = ""


class FundHit(BaseModel):
    """一条搜索候选。

    Attributes:
        matchType: 命中方式（code / name / category / pinyin / fuzzy 等），
            便于前端提示「按分类命中」「模糊命中」，不做强断言。
    """

    code: str
    name: str
    category: str = ""
    pinyin: str = ""
    matchType: str = ""


class FundInfo(BaseModel):
    """图表头部的基金信息。"""

    code: str
    name: str
    category: str = ""


class FundPoint(BaseModel):
    """净值走势图上的一个点。

    Attributes:
        date: 净值日期 YYYY-MM-DD。
        unit: 单位净值（字符串），缺失为 None。
        cumulative: 累计净值（字符串）。
        adjusted: 复权净值（字符串）。
        ma120: 120 日移动均线（字符串）；样本不足时为 None。
        ma250: 250 日移动均线（字符串）。
    """

    date: str
    unit: Optional[str] = None
    cumulative: Optional[str] = None
    adjusted: Optional[str] = None
    ma120: Optional[str] = None
    ma250: Optional[str] = None


class FundBandValues(BaseModel):
    """三条历史位置分位线。"""

    high: Optional[str] = Field(default=None, description="P80 水平线")
    avg: Optional[str] = Field(default=None, description="P50 水平线")
    low: Optional[str] = Field(default=None, description="P20 水平线")
    sampleSize: int = Field(default=0, description="参与计算的有效样本数")
    filteredOut: int = Field(default=0, description="被剔除的样本数")


class FundPosition(BaseModel):
    """最新净值在区间内的历史位置（红绿灯）。

    Attributes:
        currentPercentile: 最新值在窗口样本中的分位（0~100 的字符串）。
        zone: LOW / MID / HIGH / UNKNOWN。
        zoneLabel: 中文文案。
        latestValue: 最新净值。
        note: 口径说明，前端必须展示。
    """

    currentPercentile: Optional[str] = None
    zone: Literal["LOW", "MID", "HIGH", "UNKNOWN"] = "UNKNOWN"
    zoneLabel: str = ZONE_LABEL["UNKNOWN"]
    latestValue: Optional[str] = None
    note: str = (
        "位置分位 = 最新净值在所选区间历史净值中的排名百分比。"
        "它只说明「相对自己过去是高是低」，不是估值，也不预测涨跌。"
    )


class FundMeta(BaseModel):
    """口径与来源元信息。"""

    navType: str
    navTypeLabel: str
    highPercentile: str
    lowPercentile: str
    source: str
    sources: Dict[str, str] = Field(default_factory=dict)
    fromCache: bool = False
    isSample: bool = False
    start: str
    end: str
    pointCount: int = 0
    dataDate: Optional[str] = None
    inceptionDate: Optional[str] = Field(default=None, description="该基金最早净值日")
    maWindows: Dict[str, int] = Field(default_factory=lambda: {"ma120": 120, "ma250": 250})
    warnings: List[str] = Field(default_factory=list)


class FundNavChartData(BaseModel):
    """nav-chart 接口的 data 段。"""

    fund: FundInfo
    points: List[FundPoint] = Field(default_factory=list)
    bands: FundBandValues = Field(default_factory=FundBandValues)
    position: FundPosition = Field(default_factory=FundPosition)
    meta: FundMeta
    disclaimer: str = Field(default=FUND_DISCLAIMER)


class FundProfile(BaseModel):
    """基金档案卡数据。

    全部数值以字符串下发（沿用本项目的 Decimal 字符串约定），
    缺失字段为 None，前端显示「—」而不是补零或猜测。

    口径提醒:
        - 阶段收益率来自上游概况页快照（``syl_*`` 变量），口径与统计截止日
          由数据提供方决定，页面必须标注「以基金公司公告为准」。
        - ``inceptionDate`` 用首个净值日近似，并非基金合同成立日。
        - 规模 / 资产配置 / 持有人结构均为**最近报告期**数据，不是实时值。
    """

    code: str
    name: str
    category: str = ""
    inceptionDate: Optional[str] = None
    latestNavDate: Optional[str] = None
    unitNav: Optional[str] = None
    cumulativeNav: Optional[str] = None
    dailyGrowth: Optional[str] = None
    return1m: Optional[str] = None
    return3m: Optional[str] = None
    return6m: Optional[str] = None
    return1y: Optional[str] = None
    fundScale: Optional[str] = Field(default=None, description="最新规模（亿元）")
    scaleAsOf: Optional[str] = Field(default=None, description="规模报告期")
    manager: Optional[str] = None
    managerStar: Optional[str] = None
    managerWorkTime: Optional[str] = None
    managerFundSize: Optional[str] = None
    originalFee: Optional[str] = Field(default=None, description="原申购费率（%）")
    currentFee: Optional[str] = Field(default=None, description="当前申购费率（%）")
    minPurchase: Optional[str] = Field(default=None, description="最小申购金额（元）")
    stockRatio: Optional[str] = None
    bondRatio: Optional[str] = None
    cashRatio: Optional[str] = None
    institutionRatio: Optional[str] = None
    personalRatio: Optional[str] = None
    performanceScore: Optional[str] = None
    topHoldings: List[str] = Field(default_factory=list)
    source: str = "tiantianfund:pingzhongdata"
    fromCache: bool = False
    warnings: List[str] = Field(default_factory=list)
    disclaimer: str = (
        "基金档案为第三方公开数据快照，规模、资产配置与持有人结构为最近报告期口径，"
        "阶段收益率以基金公司公告为准。本工具不核实其准确性，不构成投资建议。"
    )
