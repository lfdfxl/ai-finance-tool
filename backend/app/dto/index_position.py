"""指数位置 DTO。

用途: 定义「大盘 → 指数位置」接口的出参结构。
模块: dto.index_position
作者: WorkBuddy
创建/更新时间: 2026-12-29
依赖: pydantic

口径约定:
    - 卡片类展示值统一以字符串下发，前端不做算术；
    - 图表序列用 float（ECharts 需要数值坐标）；
    - 分位统一给**百分数**（``23.45`` 表示 23.45%，不带 % 号）；
    - 股债利差 = 指数股息率 − 10 年期国债收益率，两者都是百分数。
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class PositionWindow(BaseModel):
    """一个回看窗口内的估值位置。"""

    label: str = Field(description="窗口名，如 全历史 / 近 10 年")
    years: Optional[int] = Field(default=None, description="窗口年数；全历史为 null")
    percentile: Optional[str] = Field(
        default=None, description="当前 PE 在该窗口内的分位（百分数，不带 %）"
    )
    zscore: Optional[str] = Field(default=None, description="当前 PE 相对窗口均值的标准差倍数")
    high: Optional[str] = Field(default=None, description="窗口内高估线（P80）")
    low: Optional[str] = Field(default=None, description="窗口内低估线（P20）")
    sampleSize: int = Field(default=0, description="窗口内有效样本数")


class PositionPoint(BaseModel):
    """PE 序列上的一个点。"""

    date: str = Field(description="交易日 YYYY-MM-DD")
    pe: Optional[float] = Field(default=None, description="滚动市盈率")
    pb: Optional[float] = Field(default=None, description="市净率（快照累积，可能为空）")
    dividendYield: Optional[float] = Field(default=None, description="股息率（快照累积，可能为空）")


class PositionBands(BaseModel):
    """全历史估值带三条参考线。"""

    high: Optional[str] = Field(default=None, description="高估线（P80）")
    avg: Optional[str] = Field(default=None, description="中位线（高低轨中点）")
    low: Optional[str] = Field(default=None, description="低估线（P20）")


class IndexPositionMeta(BaseModel):
    """口径与来源说明。"""

    asOf: str = Field(description="本次计算时间")
    tradeDate: Optional[str] = Field(default=None, description="PE 最新交易日（区间模式下为区间末交易日）")
    startDate: Optional[str] = Field(default=None, description="PE 序列起始交易日")
    rangeStart: Optional[str] = Field(default=None, description="用户自选区间起点；未指定为 null")
    rangeEnd: Optional[str] = Field(default=None, description="用户自选区间终点；未指定为 null")
    pbDate: Optional[str] = Field(default=None, description="PB / 股息率最新交易日")
    treasuryDate: Optional[str] = Field(default=None, description="国债收益率最新交易日")
    peSource: str = Field(description="PE 来源标识")
    snapshotSource: str = Field(description="PB / 股息率来源标识")
    treasurySource: str = Field(description="国债收益率来源标识")
    bandMethod: str = Field(description="估值带算法说明")
    highPercentile: str = Field(description="高估线分位")
    lowPercentile: str = Field(description="低估线分位")
    sampleSize: int = Field(default=0, description="全历史有效样本数")
    fromCache: bool = Field(default=False, description="本次是否未回源")
    warnings: List[str] = Field(default_factory=list, description="降级与口径提示")
    disclaimer: str = Field(description="免责说明")


class IndexPositionData(BaseModel):
    """指数位置分析结果。"""

    code: str = Field(description="指数代码，如 000300")
    name: str = Field(description="指数名称")
    pe: Optional[str] = Field(default=None, description="当前滚动市盈率")
    pb: Optional[str] = Field(default=None, description="当前市净率")
    dividendYield: Optional[str] = Field(default=None, description="当前股息率（百分数）")
    yield10y: Optional[str] = Field(default=None, description="10 年期国债收益率（百分数）")
    erp: Optional[str] = Field(default=None, description="股债利差（股息率 − 国债收益率，百分数）")
    bands: PositionBands = Field(description="全历史估值带")
    windows: List[PositionWindow] = Field(default_factory=list, description="多窗口分位")
    points: List[PositionPoint] = Field(default_factory=list, description="PE 序列（按日期升序）")
    meta: IndexPositionMeta = Field(description="口径与来源")
