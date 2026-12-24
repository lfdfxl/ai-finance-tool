"""大盘数据 DTO。

用途: 定义「大盘数据」接口的出参结构。
模块: dto.market
作者: WorkBuddy
创建/更新时间: 2026-11-27
依赖: pydantic

口径约定:
    - 卡片类**展示值**统一以字符串下发（沿用 peer 模块约定），前端不做浮点运算，
      避免 3606.4900000000002 这种尾巴；
    - **图表序列**用 float：ECharts 需要数值坐标，字符串会导致排序与缩放异常；
    - 涨跌幅、振幅直接给百分数（``3.73`` 表示 3.73%，不带 % 号）；
    - 成交额折算为**亿元**、成交量折算为**亿手**，保留两位；
    - ``direction`` 由后端判定（up/down/flat），前端只负责配色，不再自己比较。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class MarketIndexItem(BaseModel):
    """一个指数的当日快照（展示用，全部为格式化好的字符串）。"""

    code: str = Field(description="内部代码，如 SH000001")
    name: str = Field(description="指数名称")
    price: str = Field(description="最新点位")
    change: str = Field(description="涨跌点数（带正负号）")
    changePct: str = Field(description="涨跌幅百分数，不带 %")
    open: str = Field(description="今开")
    high: str = Field(description="最高")
    low: str = Field(description="最低")
    preClose: str = Field(description="昨收")
    amplitude: str = Field(description="振幅百分数，不带 %")
    volume: str = Field(description="成交量，亿手")
    amount: str = Field(description="成交额，亿元")
    direction: Literal["up", "down", "flat"] = Field(description="涨跌方向，决定前端配色")


class IntradayPoint(BaseModel):
    """分时图上的一个点。"""

    time: str = Field(description="时间，HH:MM")
    price: float = Field(description="指数点位")
    avgPrice: Optional[float] = Field(default=None, description="均价（分时黄线）")
    volume: Optional[float] = Field(default=None, description="该分钟成交量（手）")


class IntradaySeries(BaseModel):
    """当日分时序列。"""

    date: str = Field(description="交易日，YYYY-MM-DD；非交易日可能为空")
    preClose: Optional[float] = Field(default=None, description="昨收点位，用于画基准线")
    points: List[IntradayPoint] = Field(default_factory=list, description="按时间升序")


class DailyBar(BaseModel):
    """一根指数日线（图表用数值）。"""

    date: str = Field(description="交易日")
    open: float = Field(description="开盘点位")
    close: float = Field(description="收盘点位")
    high: float = Field(description="最高点位")
    low: float = Field(description="最低点位")
    volume: Optional[float] = Field(
        default=None,
        description="成交量，亿手（东财与腾讯两个源都提供，故副图统一用它）",
    )


class DailySeries(BaseModel):
    """近 N 日日线序列。"""

    days: int = Field(description="请求的交易日数量")
    bars: List[DailyBar] = Field(default_factory=list, description="按日期升序")


class MarketSummary(BaseModel):
    """主要指数的横向汇总（只统计接口返回的这几个指数，不是全市场涨跌家数）。"""

    upCount: int = Field(description="上涨指数个数")
    downCount: int = Field(description="下跌指数个数")
    flatCount: int = Field(description="平盘指数个数")
    totalAmount: str = Field(description="这些指数的成交额合计，亿元")
    leaderCode: Optional[str] = Field(default=None, description="涨幅最大的指数代码")
    laggardCode: Optional[str] = Field(default=None, description="跌幅最大的指数代码")


class MarketMeta(BaseModel):
    """数据来源与口径说明。"""

    asOf: str = Field(description="本次取数时间，YYYY-MM-DD HH:MM:SS")
    tradeDate: str = Field(description="分时对应的交易日")
    source: str = Field(description="数据来源标识")
    cacheTtlSeconds: int = Field(
        default=20,
        description="进程内缓存时长：数据最多比此刻旧这么多秒；0 表示每次都回源",
    )
    isSample: bool = Field(default=False, description="是否示例数据（大盘数据不提供示例）")
    warnings: List[str] = Field(
        default_factory=list,
        description="降级提示：某段数据取不到时说明原因，页面照常展示其余部分",
    )
    disclaimer: str = Field(description="免责声明，前端强制展示")


class MarketOverview(BaseModel):
    """大盘数据接口的 data 段。"""

    model_config = ConfigDict(use_enum_values=True)

    selected: str = Field(description="当前选中的指数代码")
    indexes: List[MarketIndexItem] = Field(default_factory=list, description="指数卡片列表")
    intraday: IntradaySeries = Field(description="选中指数的当日分时")
    daily: DailySeries = Field(description="选中指数的近 N 日日线")
    summary: MarketSummary = Field(description="指数横向汇总")
    meta: MarketMeta = Field(description="来源与口径")


class TurnoverPoint(BaseModel):
    """量能图上的一个交易日。"""

    date: str = Field(description="交易日 YYYY-MM-DD")
    amount: Optional[float] = Field(
        default=None, description="沪深两市成交额合计，亿元；任一市场缺数据时为空"
    )
    volume: Optional[float] = Field(
        default=None, description="沪深两市成交量合计，亿手；任一市场缺数据时为空"
    )
    overlayAmount: Optional[float] = Field(
        default=None, description="叠加个股的成交额，亿元；未叠加时为空"
    )


class TurnoverMeta(BaseModel):
    """量能图的数据来源与缓存状态。"""

    asOf: str = Field(description="本次取数时间")
    years: int = Field(description="请求的年数")
    start: str = Field(description="实际起始日")
    end: str = Field(description="实际结束日")
    source: str = Field(description="数据来源标识")
    indexCodes: List[str] = Field(default_factory=list, description="参与合计的市场指数")
    fromCache: bool = Field(default=True, description="本次是否有新增回源（false 表示补过数据）")
    warnings: List[str] = Field(default_factory=list, description="降级或口径提示")
    disclaimer: str = Field(description="免责声明")


class MarketTurnover(BaseModel):
    """``/market/turnover`` 的 data 段。"""

    points: List[TurnoverPoint] = Field(default_factory=list, description="按日期升序")
    overlayCode: Optional[str] = Field(default=None, description="叠加的个股代码")
    meta: TurnoverMeta = Field(description="来源与口径")


class MarketKlineMeta(BaseModel):
    """``/market/kline`` 的数据来源与状态。"""

    asOf: str = Field(description="本次取数时间，YYYY-MM-DD HH:MM:SS")
    code: str = Field(description="指数代码")
    period: Literal["day", "week", "month"] = Field(description="K 线周期")
    source: str = Field(description="实际命中的数据源厂商（自动切换后的真实来源）")
    isSample: bool = Field(default=False, description="是否示例数据（不提供示例）")
    warnings: List[str] = Field(default_factory=list, description="降级/缓存提示")
    disclaimer: str = Field(description="免责声明，前端强制展示")


class MarketKline(BaseModel):
    """``/market/kline`` 的 data 段：按收盘价形成的历史日/周/月 K 线。"""

    code: str = Field(description="指数代码")
    name: str = Field(description="指数名称")
    period: Literal["day", "week", "month"] = Field(description="K 线周期")
    limit: int = Field(description="请求的 K 线根数（日期区间模式下为取数上限）")
    start: Optional[str] = Field(default=None, description="请求的起始日期 YYYY-MM-DD，None 表示按 limit 取最近 N 根")
    end: Optional[str] = Field(default=None, description="请求的结束日期 YYYY-MM-DD")
    rangeFrom: Optional[str] = Field(default=None, description="实际返回的首根 K 线日期")
    rangeTo: Optional[str] = Field(default=None, description="实际返回的末根 K 线日期")
    bars: List[DailyBar] = Field(default_factory=list, description="按日期升序")
    meta: MarketKlineMeta = Field(description="来源与口径")
