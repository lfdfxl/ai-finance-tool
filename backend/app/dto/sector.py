"""板块视图 DTO。

用途: 定义「大盘 → 板块」的列表与详情出参。
模块: dto.sector
作者: WorkBuddy
创建/更新时间: 2026-11-29
依赖: pydantic

精度约定:
    本视图只用于画折线（还要做同框归一化），数值一律用 float 下发，
    与 ``dto.market`` 的日线保持一致；不涉及金额结算，不做 Decimal 字符串化。
    估值带的三条参考线同样给 float，前端直接画水平线。
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import BandMethod, DISCLAIMER


class SectorBrief(BaseModel):
    """板块列表里的一项。"""

    code: str = Field(description="同花顺行业代码，如 881121")
    name: str = Field(description="行业名称")
    close: Optional[float] = Field(default=None, description="板块指数最新收盘点位")
    changePct: Optional[float] = Field(default=None, description="最新交易日涨跌幅（%）")
    direction: str = Field(default="flat", description="涨跌方向 up/down/flat")
    valuationAvailable: bool = Field(
        default=False, description="是否已能提供平均/加权 PE、PB（成分口径可对齐才算）"
    )
    sampleSize: int = Field(default=0, description="最近一次聚合的成分股数量")


class SectorListMeta(BaseModel):
    """板块列表的来源与口径。"""

    asOf: str = Field(description="本次取数时间")
    tradeDate: Optional[str] = Field(default=None, description="板块指数最新交易日")
    valuationDate: Optional[str] = Field(default=None, description="估值数据最新交易日")
    source: str = Field(description="板块指数数据来源")
    valuationSource: str = Field(description="板块估值数据来源")
    fromCache: bool = Field(default=True, description="本次是否回源过上游")
    warnings: List[str] = Field(default_factory=list, description="降级或口径提示")
    disclaimer: str = Field(default=DISCLAIMER)


class SectorCatalog(BaseModel):
    """``/market/sectors`` 的 data 段。"""

    items: List[SectorBrief] = Field(default_factory=list, description="按同花顺顺序")
    meta: SectorListMeta = Field(description="来源与口径")


class SectorPoint(BaseModel):
    """板块图上的一个交易日。"""

    date: str = Field(description="交易日 YYYY-MM-DD")
    close: Optional[float] = Field(default=None, description="板块指数收盘点位")
    avgPe: Optional[float] = Field(default=None, description="成分股 PE(TTM) 算术平均（仅正样本）")
    avgPb: Optional[float] = Field(default=None, description="成分股 PB(MRQ) 算术平均（仅正样本）")
    weightedPe: Optional[float] = Field(default=None, description="整体法 PE：Σ总市值 / Σ净利润")
    weightedPb: Optional[float] = Field(default=None, description="整体法 PB：Σ总市值 / Σ净资产")


class SectorBandValues(BaseModel):
    """单个指标的三条参考线。"""

    high: Optional[float] = Field(default=None, description="高估线（默认 P80）")
    avg: Optional[float] = Field(default=None, description="中位线（高低轨中点）")
    low: Optional[float] = Field(default=None, description="低估线（默认 P20）")
    sampleSize: int = Field(default=0, description="参与计算的有效样本数")
    filteredOut: int = Field(default=0, description="被剔除的样本数（非正/缺失）")


class SectorBands(BaseModel):
    """板块五个序列各自的估值带。"""

    index: SectorBandValues = Field(default_factory=SectorBandValues, description="板块指数点位")
    avgPe: SectorBandValues = Field(default_factory=SectorBandValues)
    avgPb: SectorBandValues = Field(default_factory=SectorBandValues)
    weightedPe: SectorBandValues = Field(default_factory=SectorBandValues)
    weightedPb: SectorBandValues = Field(default_factory=SectorBandValues)


class OverlayPoint(BaseModel):
    """叠加序列上的一个交易日。"""

    date: str = Field(description="交易日 YYYY-MM-DD")
    close: Optional[float] = Field(default=None, description="收盘价 / 指数点位")
    pe: Optional[float] = Field(default=None, description="PE(TTM)，仅个股叠加时有值")
    pb: Optional[float] = Field(default=None, description="PB(MRQ)，仅个股叠加时有值")


class OverlaySeries(BaseModel):
    """一条叠加序列。"""

    code: str = Field(description="代码")
    name: str = Field(description="名称")
    kind: str = Field(description="stock / market")
    points: List[OverlayPoint] = Field(default_factory=list, description="按日期升序")


class SectorOverlay(BaseModel):
    """同框对比用的叠加数据（前端按首日归一化为 100 后共用一个比例尺）。"""

    stock: Optional[OverlaySeries] = Field(default=None, description="叠加个股")
    market: Optional[OverlaySeries] = Field(default=None, description="对照大盘指数")


class SectorMeta(BaseModel):
    """板块详情的来源、口径与缓存状态。"""

    model_config = ConfigDict(use_enum_values=True)

    asOf: str = Field(description="本次取数时间")
    tradeDate: Optional[str] = Field(default=None, description="板块指数最新交易日")
    start: str = Field(description="实际起始日")
    end: str = Field(description="实际结束日")
    days: int = Field(description="请求的交易日根数")
    source: str = Field(description="板块指数数据来源")
    valuationSource: str = Field(description="板块估值数据来源")
    boardNames: List[str] = Field(
        default_factory=list, description="该板块对应的申万二级板块（估值聚合口径）"
    )
    sampleSize: int = Field(default=0, description="最近一次聚合的成分股数量")
    bandMethod: BandMethod = Field(default=BandMethod.QUANTILE, description="估值带算法")
    highPercentile: str = Field(description="高分位")
    lowPercentile: str = Field(description="低分位")
    fromCache: bool = Field(default=True, description="本次是否回源过上游")
    warnings: List[str] = Field(default_factory=list, description="降级或口径提示")
    dataWarnings: List[str] = Field(
        default_factory=list,
        description="数据完整性提示（历史不足、区间缺口等），前端展示在图表上方",
    )
    disclaimer: str = Field(default=DISCLAIMER)


class SectorDetail(BaseModel):
    """``/market/sectors/{code}`` 的 data 段。"""

    code: str = Field(description="同花顺行业代码")
    name: str = Field(description="行业名称")
    points: List[SectorPoint] = Field(default_factory=list, description="按日期升序")
    bands: SectorBands = Field(default_factory=SectorBands, description="五条序列的估值带")
    overlay: SectorOverlay = Field(default_factory=SectorOverlay, description="同框对比数据")
    meta: SectorMeta = Field(description="来源与口径")
