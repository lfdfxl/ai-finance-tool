"""数据源抽象层（Provider 协议）。

用途: 定义统一的数据源接口与传输对象，使上层服务与具体供应商解耦。
模块: datasource.base
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: app.domain.enums, app.domain.valuation

设计动机（合规相关）:
    上游行情/财务数据的许可与可用性会随时间变化。本层把「取数」收敛为
    一个协议，新增/替换供应商只需实现 ``MarketDataProvider``，
    业务逻辑（分位计算、缓存、响应组装）完全复用，且**不伪造任何真实数据源**：
    每个 provider 必须声明 ``name`` 与 ``license_note``，并在数据行上标记
    ``source`` 与 ``is_sample``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional, Protocol, Sequence, runtime_checkable

from app.domain.enums import Adjust, Market


@dataclass(frozen=True)
class StockHit:
    """搜索命中的一只证券。

    Attributes:
        market: 市场。
        code: 证券代码（A 股 6 位 / 港股 5 位）。
        name: 证券简称。
        pinyin: 拼音首字母（大写），数据源未提供时为 None。
        currency: 交易币种。
        source: 提供该结果的 provider 名称。
        listed_date: 上市日期（可选）。
    """

    market: Market
    code: str
    name: str
    pinyin: Optional[str]
    currency: str
    source: str
    listed_date: Optional[str] = None


@dataclass
class MetricRow:
    """一天的指标数据行。

    Attributes:
        trade_date: 交易日（本地交易日，非 UTC 换算）。
        close_price: 不复权收盘价。
        adjusted_close: 复权收盘价；None 表示该 provider 未提供。
        pe_ttm: 市盈率 TTM；亏损股可能为负。
        pb_mrq: 市净率 MRQ。
        source: 字段级来源标识（如 ``eastmoney:kline``）。
        is_sample: 是否示例数据。
        pe_granularity: PE 的数据粒度，``DAILY`` / ``REPORT_PERIOD``。
        pb_granularity: PB 的数据粒度。
    """

    trade_date: date
    close_price: Optional[Decimal] = None
    adjusted_close: Optional[Decimal] = None
    pe_ttm: Optional[Decimal] = None
    pb_mrq: Optional[Decimal] = None
    source: str = ""
    is_sample: bool = False
    pe_granularity: str = "DAILY"
    pb_granularity: str = "DAILY"


@dataclass
class ProviderResult:
    """一次取数的结果包装。

    Attributes:
        rows: 指标行（按 trade_date 升序）。
        provider: 实际生效的 provider 名称。
        is_sample: 是否示例数据。
        sources: 字段 -> 来源标识的映射。
        granularity: 指标 -> 粒度 的映射。
        warnings: 面向用户的降级提示（如「港股 PE/PB 仅有报告期粒度」）。
    """

    rows: list[MetricRow] = field(default_factory=list)
    provider: str = ""
    is_sample: bool = False
    sources: dict[str, str] = field(default_factory=dict)
    granularity: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class ProviderUnavailableError(RuntimeError):
    """provider 当前不可用（未配置密钥 / 网络失败 / 上游改版）。"""


@runtime_checkable
class MarketDataProvider(Protocol):
    """行情与估值数据源协议。

    实现方必须保证：
        1. 不伪造数据。取不到就抛 ``ProviderUnavailableError`` 或返回空列表。
        2. 声明 ``name`` 与 ``license_note`` 作为来源与许可说明；
           原 ``data_sources`` 登记表已停用（013 迁移），不依赖它做运行时判断。
        3. 所有数值在返回前已转为 ``Decimal``，禁止 float 外泄。
    """

    #: provider 唯一标识，如 ``eastmoney``
    name: str
    #: 许可/授权说明（来源合规性说明，运行时不写库）
    license_note: str

    def available(self) -> bool:
        """当前环境是否可用（密钥、依赖、开关均已满足）。

        Returns:
            True 表示可以调用。
        """
        ...

    def search(self, keyword: str, market: Optional[Market], limit: int) -> Sequence[StockHit]:
        """按代码 / 名称 / 拼音首字母模糊搜索。

        Args:
            keyword: 关键字。
            market: 市场过滤，None 表示不限。
            limit: 返回上限。

        Returns:
            候选列表，按相关度排序。

        Raises:
            ProviderUnavailableError: 数据源不可用。
        """
        ...

    def fetch_daily(
        self,
        market: Market,
        code: str,
        name: str,
        start: date,
        end: date,
        adjust: Adjust,
    ) -> ProviderResult:
        """拉取区间内的日频指标序列。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称（部分接口需要）。
            start: 区间起（含）。
            end: 区间止（含）。
            adjust: 复权方式。

        Returns:
            ``ProviderResult``。区间内无数据时 ``rows`` 为空列表。

        Raises:
            ProviderUnavailableError: 数据源不可用。
        """
        ...
