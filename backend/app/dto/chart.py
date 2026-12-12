"""估值图表相关 DTO。

用途: 定义 GET /api/v1/stocks/{market}/{code}/valuation-chart 的入参与出参。
模块: dto.chart
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: pydantic, app.domain.enums, app.domain.valuation

精度约定:
    所有金额、价格、PE、PB 一律以**字符串**下发（如 ``"9.4000"``），
    前端使用 decimal.js 解析后再计算/展示，避免 JSON number -> IEEE754
    双精度转换造成的精度损失（例如 0.1+0.2 !== 0.3）。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.enums import Adjust, BandMethod, DISCLAIMER, Market, Metric

#: 单次查询允许的最大跨度（年），防止请求超大区间拖垮上游
MAX_RANGE_YEARS = 20
#: 单次查询返回的最大数据点数
MAX_POINTS = 6000


class ValuationChartQuery(BaseModel):
    """估值图表的查询参数。

    Attributes:
        start: 区间起始日期（含），格式 YYYY-MM-DD。
        end: 区间结束日期（含），格式 YYYY-MM-DD。
        adjust: 复权方式，默认 QFQ。
        activeMetric: 前端当前选中的指标，默认 PE。
        bandMethod: 估值带算法，默认 QUANTILE。
        highPercentile: 高分位，默认 0.8。
        lowPercentile: 低分位，默认 0.2。
        tzOffsetMinutes: 客户端时区相对 UTC 的偏移分钟数，用于展示换算。

    Raises:
        ValueError: 起止倒置、跨度超限、分位越界。
    """

    model_config = ConfigDict(use_enum_values=True)

    start: date = Field(description="起始日期 YYYY-MM-DD")
    end: date = Field(description="结束日期 YYYY-MM-DD")
    adjust: Adjust = Field(default=Adjust.QFQ, description="复权方式")
    activeMetric: Metric = Field(default=Metric.PE, description="当前选中指标")
    bandMethod: BandMethod = Field(default=BandMethod.QUANTILE, description="估值带算法")
    highPercentile: Decimal = Field(default=Decimal("0.8"), ge=Decimal("0.5"), le=Decimal("1"))
    lowPercentile: Decimal = Field(default=Decimal("0.2"), ge=Decimal("0"), le=Decimal("0.5"))
    tzOffsetMinutes: int = Field(default=480, ge=-720, le=840, description="客户端时区偏移（分钟）")

    @field_validator("highPercentile", "lowPercentile", mode="before")
    @classmethod
    def _to_decimal(cls, v):
        """把字符串/数字统一转 Decimal，拒绝 float 精度陷阱。"""
        if isinstance(v, Decimal):
            return v
        return Decimal(str(v))

    @model_validator(mode="after")
    def _check_range(self) -> "ValuationChartQuery":
        """校验区间合法性与跨度上限。"""
        if self.start > self.end:
            raise ValueError("起始日期不能晚于结束日期")
        span_days = (self.end - self.start).days
        if span_days > MAX_RANGE_YEARS * 366:
            raise ValueError(f"查询区间不得超过 {MAX_RANGE_YEARS} 年")
        if self.lowPercentile >= self.highPercentile:
            raise ValueError("低估分位必须小于高估分位")
        return self

    @property
    def start_dt(self) -> datetime:
        """区间起始（UTC naive datetime，00:00:00）。"""
        return datetime(self.start.year, self.start.month, self.start.day)

    @property
    def end_dt(self) -> datetime:
        """区间结束（UTC naive datetime，00:00:00）。"""
        return datetime(self.end.year, self.end.month, self.end.day)


class ChartStockInfo(BaseModel):
    """图表头部展示的标的信息。"""

    model_config = ConfigDict(use_enum_values=True)

    market: Market
    code: str
    name: str
    currency: str


class ChartPoint(BaseModel):
    """图表上的一个数据点（横轴为交易日）。

    Attributes:
        date: 交易日 YYYY-MM-DD。
        price: 复权后收盘价（字符串）；数据源未提供时为 None（前端断线，不补零）。
        pe: PE(TTM)（字符串）；亏损股为负值时原样返回，分位计算时会剔除。
        pb: PB(MRQ)（字符串）。
    """

    date: str
    price: Optional[str] = None
    pe: Optional[str] = None
    pb: Optional[str] = None


class BandValues(BaseModel):
    """单个指标的三条估值线。"""

    high: Optional[str] = Field(default=None, description="高估线（默认 P80）")
    avg: Optional[str] = Field(default=None, description="平均线（默认 P50 / 均值）")
    low: Optional[str] = Field(default=None, description="低估线（默认 P20）")
    sampleSize: int = Field(default=0, description="参与计算的有效样本数")
    filteredOut: int = Field(
        default=0, description="被剔除的样本数（非正、缺失、抽样与极端值）"
    )
    current: Optional[str] = Field(default=None, description="区间内最后一个有效值")
    currentPercentile: Optional[str] = Field(
        default=None, description="当前值在样本中的分位，0~1；样本不足或口径不适用时为空"
    )
    zScore: Optional[str] = Field(
        default=None, description="当前值相对样本均值的标准差倍数"
    )


class BandSet(BaseModel):
    """三个指标各自的估值带。"""

    price: BandValues = Field(default_factory=BandValues)
    pe: BandValues = Field(default_factory=BandValues)
    pb: BandValues = Field(default_factory=BandValues)


class BandCurve(BaseModel):
    """价格空间的三条估值带曲线（与 ``points`` 等长）。

    与 ``BandSet`` 的区别: ``BandSet`` 是三条**常数**（区间分位），
    这里是与 ``points`` 逐点对应的**曲线**。

    曲线的构成: 取区间 PE 的 P80/P50/P20 作为固定倍数，乘以各时点的
    每股收益 ``EPS = 价格 / PE``。因此曲线在财报披露日呈台阶移动，
    台阶之间与价格完全同步 —— 这正是「当时按这个 PE 倍数该值多少钱」的定义。

    Attributes:
        high: 高估倍数（默认 PE 的 P80）对应的价格序列。
        avg: 中位倍数（默认 PE 的 P50）对应的价格序列。
        low: 低估倍数（默认 PE 的 P20）对应的价格序列。
        peMultiples: 三条曲线各自使用的 PE 倍数，前端用于图例与说明。
    """

    high: List[Optional[str]] = Field(default_factory=list)
    avg: List[Optional[str]] = Field(default_factory=list)
    low: List[Optional[str]] = Field(default_factory=list)
    peMultiples: Dict[str, Optional[str]] = Field(
        default_factory=dict, description="三条曲线使用的 PE 倍数（high/avg/low）"
    )



class ChartMeta(BaseModel):
    """图表元信息（口径透传，前端用于渲染角标与说明）。"""

    model_config = ConfigDict(use_enum_values=True)

    adjust: Adjust = Field(description="本次实际生效的复权方式")
    adjustLabel: str = Field(description="复权方式中文文案")
    bandMethod: BandMethod = Field(description="估值带算法")
    highPercentile: str = Field(description="高分位")
    lowPercentile: str = Field(description="低分位")
    peDefinition: str = Field(default="TTM", description="PE 口径")
    pbDefinition: str = Field(default="MRQ", description="PB 口径")
    priceField: str = Field(description="points.price 实际采用的字段")
    source: str = Field(description="数据来源标识")
    sources: Dict[str, str] = Field(default_factory=dict, description="各字段的数据来源")
    isSample: bool = Field(default=False, description="是否示例数据")
    peGranularity: str = Field(
        default="DAILY", description="PE 数据粒度：DAILY / REPORT_PERIOD / UNAVAILABLE"
    )
    pbGranularity: str = Field(
        default="DAILY", description="PB 数据粒度：DAILY / REPORT_PERIOD / UNAVAILABLE"
    )
    fromCache: bool = Field(default=False, description="是否命中本地缓存")
    tzOffsetMinutes: int = Field(default=480, description="客户端时区偏移（分钟）")
    dataDate: Optional[str] = Field(default=None, description="数据最新交易日")
    bandNote: Optional[str] = Field(
        default=None,
        description="估值线的样本口径说明（抽样步长、去极值规则），前端原样展示",
    )


class ValuationChartData(BaseModel):
    """valuation-chart 接口的 data 段。

    Attributes:
        stock: 标的信息。
        activeMetric: 当前选中指标。
        points: 数据点序列（升序）。
        bands: 三个指标的估值带。
        meta: 口径与来源元信息。
        disclaimer: 免责声明（恒常返回，前端强制展示）。
    """

    model_config = ConfigDict(use_enum_values=True)

    stock: ChartStockInfo
    activeMetric: Metric
    points: List[ChartPoint] = Field(default_factory=list)
    bands: BandSet = Field(default_factory=BandSet)
    priceBands: Optional[BandCurve] = Field(
        default=None,
        description="股价空间的 PE Band 曲线（EPS×分位PE）；PE 数据不可用时为 None",
    )
    meta: ChartMeta
    disclaimer: str = Field(default=DISCLAIMER)
