"""同业对比 DTO。

用途: 定义多股对比接口的入参与出参，并把**指标口径**收敛为一份常量，
      前端按 ``metrics`` 数组渲染表头，避免前后端各写一套指标定义。
模块: dto.peer
作者: WorkBuddy
创建/更新时间: 2026-10-27
依赖: pydantic, app.domain.enums

口径约定:
    - 所有数值以**字符串**下发（沿用项目既有约定），前端展示时不需要再做浮点运算；
    - 金额统一折算为**亿元**，百分比字段直接给百分数（如 ``1.12`` 表示 1.12%）；
    - 财务类指标是**最新报告期**口径（如「2026中报」），不是 TTM ——
      因此响应里必须带 ``reportPeriod``，前端要显示出来；
    - ``direction`` 决定排名方向：``asc`` 表示越小越靠前（PE/PB），
      ``desc`` 表示越大越靠前（市值/ROE/增速），``none`` 表示只展示不排名。
"""

from __future__ import annotations

import re
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: 一次对比的最少/最多标的数
MIN_PEERS = 2
MAX_PEERS = 6

#: 指标分组（前端按组渲染分区）
MetricGroup = Literal["quote", "scale", "valuation", "profit", "growth", "solvency"]

#: 排名方向
MetricDirection = Literal["asc", "desc", "none"]

#: 允许的代码串：逗号分隔，可带 sh/sz/bj 前缀，至少 1 个
_CODES_RE = re.compile(r"^[0-9A-Za-z,.\s]{5,120}$")


class MetricSpec(BaseModel):
    """一个对比指标的元数据（单品，非某只股票的取值）。

    Attributes:
        key: 指标键（同时是 ``metrics`` 字典的键）。
        label: 中文名。
        unit: 单位（``元`` / ``亿元`` / ``%`` / ``倍``，无量纲为空串）。
        group: 分组。
        direction: 排名方向。
        aggregatable: 是否提供行业基准（中位数/均值）。
        note: 口径提示。
    """

    key: str
    label: str
    unit: str
    group: MetricGroup
    direction: MetricDirection
    aggregatable: bool
    note: str = ""


#: 指标清单 —— **单一事实来源**。新增指标只需在这里加一条，
#: 并在 ``PeerService`` 的取值函数里补上映射。
METRIC_SPECS: tuple[MetricSpec, ...] = (
    # ---- 行情 ----
    MetricSpec(key="price", label="最新价", unit="元", group="quote",
               direction="none", aggregatable=False),
    MetricSpec(key="changePct", label="涨跌幅", unit="%", group="quote",
               direction="none", aggregatable=True),
    MetricSpec(key="amount", label="成交额", unit="亿元", group="quote",
               direction="none", aggregatable=True),
    MetricSpec(key="turnoverRate", label="换手率", unit="%", group="quote",
               direction="none", aggregatable=True),
    MetricSpec(key="volumeRatio", label="量比", unit="", group="quote",
               direction="none", aggregatable=True),
    MetricSpec(key="positionIn52w", label="一年区间位置", unit="%", group="quote",
               direction="none", aggregatable=False,
               note="0%=贴近一年最低，100%=贴近一年最高"),
    # ---- 规模 ----
    MetricSpec(key="totalMarketCap", label="总市值", unit="亿元", group="scale",
               direction="desc", aggregatable=True),
    MetricSpec(key="floatMarketCap", label="流通市值", unit="亿元", group="scale",
               direction="desc", aggregatable=True),
    # ---- 估值 ----
    MetricSpec(key="peTtm", label="PE(TTM)", unit="倍", group="valuation",
               direction="asc", aggregatable=True,
               note="亏损股为负，不参与行业分位计算"),
    MetricSpec(key="peDynamic", label="PE(动态)", unit="倍", group="valuation",
               direction="asc", aggregatable=True),
    MetricSpec(key="pb", label="PB(MRQ)", unit="倍", group="valuation",
               direction="asc", aggregatable=True),
    # ---- 盈利 ----
    MetricSpec(key="roe", label="ROE(加权)", unit="%", group="profit",
               direction="desc", aggregatable=True,
               note="最新报告期，非年化"),
    MetricSpec(key="grossMargin", label="毛利率", unit="%", group="profit",
               direction="desc", aggregatable=True),
    MetricSpec(key="netMargin", label="净利率", unit="%", group="profit",
               direction="desc", aggregatable=True),
    # ---- 成长 ----
    MetricSpec(key="revenueGrowth", label="营收同比", unit="%", group="growth",
               direction="desc", aggregatable=True),
    MetricSpec(key="profitGrowth", label="净利同比", unit="%", group="growth",
               direction="desc", aggregatable=True),
    # ---- 财务结构 ----
    MetricSpec(key="debtRatio", label="资产负债率", unit="%", group="solvency",
               direction="none", aggregatable=True,
               note="银行等金融企业与工商企业不可直接比较，故不排名"),
)

#: 可排名的指标键（direction != none）
RANKED_KEYS: tuple[str, ...] = tuple(
    m.key for m in METRIC_SPECS if m.direction != "none"
)


class PeerCompareQuery(BaseModel):
    """GET /api/v1/stocks/peer-compare 的查询参数。

    Attributes:
        codes: 逗号分隔的 A 股代码，2..6 只；支持 ``600519`` / ``sh600519`` 写法。
    """

    codes: str = Field(min_length=5, max_length=120, description="逗号分隔的 A 股代码")

    @field_validator("codes")
    @classmethod
    def _check_codes(cls, v: str) -> str:
        """校验字符集，避免把任意串透传到上游。"""
        text = v.strip()
        if not text:
            raise ValueError("至少要选择一只股票")
        if not _CODES_RE.match(text):
            raise ValueError("代码串包含不支持的字符")
        return text


class IndustryBrief(BaseModel):
    """个股所属行业（精简）。

    Attributes:
        boardCode: 板块代码（纯数字）。
        name: 二级行业名。
        parentName: 一级行业名。
        level: 采用层级（2=二级，1=一级兜底）。
    """

    boardCode: str
    name: str
    parentName: str
    level: int


class MetricRank(BaseModel):
    """某指标在同业中的排名。

    Attributes:
        rank: 名次（1 = 按 direction 最优）。
        total: 参与排名的同业家数（含自身）。
        percentile: 0..100，表示「低于该股的同业占比」，便于画雷达图。
    """

    rank: int
    total: int
    percentile: str


class PeerStock(BaseModel):
    """对比表中的一只股票。

    Attributes:
        code: 6 位代码。
        name: 证券简称。
        industry: 所属行业；取不到为 None。
        reportPeriod: 财报口径（如「2026中报」）；无财报为 None。
        quoteTime: 行情时间。
        metrics: 指标键 -> 值字符串（缺失为 None）。
        ranks: 指标键 -> 排名（仅 direction != none 且有同业样本时存在）。
        sources: 该股各字段组的来源标识。
        warnings: 该股维度的降级提示。
    """

    code: str
    name: str
    industry: Optional[IndustryBrief] = None
    reportPeriod: Optional[str] = None
    quoteTime: str = ""
    metrics: Dict[str, Optional[str]] = Field(default_factory=dict)
    ranks: Dict[str, MetricRank] = Field(default_factory=dict)
    sources: Dict[str, str] = Field(default_factory=dict)
    warnings: List[str] = Field(default_factory=list)


class IndustryBenchmark(BaseModel):
    """一个行业的基准值（由成分股实时快照计算）。

    Attributes:
        boardCode: 板块代码。
        name: 行业名。
        parentName: 一级行业名。
        peerCount: 成分股家数（已剔除 B 股）。
        sampled: 实际取到行情的家数。
        medians: 指标键 -> 中位数（字符串）。
        means: 指标键 -> 均值（字符串）。
        members: 成分股代码（供前端判断重叠）。
    """

    boardCode: str
    name: str
    parentName: str
    peerCount: int
    sampled: int
    medians: Dict[str, Optional[str]] = Field(default_factory=dict)
    means: Dict[str, Optional[str]] = Field(default_factory=dict)
    members: List[str] = Field(default_factory=list)


class PeerCompareData(BaseModel):
    """同业对比接口的 data 段。

    Attributes:
        asOf: 数据日期（本地日期）。
        metrics: 指标元数据清单（表头来源）。
        stocks: 对比标的（顺序与请求一致）。
        industries: 涉及到的行业基准（按 boardCode 去重）。
        primaryIndustryCode: 第一只股票所属行业，前端默认展开。
        warnings: 全局降级提示。
        sources: 字段组 -> 来源标识。
        disclaimer: 免责声明。
        fromCache: 是否命中服务端短缓存。
    """

    model_config = ConfigDict(use_enum_values=True)

    asOf: str
    metrics: List[MetricSpec] = Field(default_factory=list)
    stocks: List[PeerStock] = Field(default_factory=list)
    industries: List[IndustryBenchmark] = Field(default_factory=list)
    primaryIndustryCode: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
    sources: Dict[str, str] = Field(default_factory=dict)
    disclaimer: str = ""
    fromCache: bool = False
