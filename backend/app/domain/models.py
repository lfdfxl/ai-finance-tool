"""SQLAlchemy ORM 模型（数据模型定义）。

用途: 定义 stocks / daily_metrics / metrics_coverage / search_histories /
      valuation_bands_cache 五张股票模块表，以及
      funds / fund_nav / fund_nav_coverage 三张基金模块表。
      未使用的 data_sources 已由 013 迁移重命名为 data_sources_disabled 并移除模型。
模块: domain.models
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy, app.db.types, app.domain.enums

口径说明:
    - 所有时间列均以 UTC 存储（naive UTC，由应用层负责时区换算与展示）。
    - close_price 为**不复权**收盘价；adjusted_close 为按 adjust 参数复权后的收盘价。
    - pe_ttm / pb_mrq 为估值口径，与复权方式无关（估值基于总市值，不随复权变动）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.db.types import DecimalText, ScaledDecimal


def utcnow() -> datetime:
    """返回当前 UTC 时间（naive，去掉 tzinfo 以便统一入库）。

    Returns:
        无时区信息的 UTC datetime。
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    """所有 ORM 模型的声明式基类。"""


class Stock(Base):
    """股票基础信息表。

    唯一索引: (market, code)。

    Attributes:
        id: 自增主键。
        market: 市场，取值 ``A_SHARE`` / ``HK``。
        code: 证券代码，A 股 6 位、港股 5 位。
        name: 证券简称。
        pinyin: 拼音首字母（大写，用于模糊匹配）。
        currency: 交易币种，``CNY`` / ``HKD``。
        status: 状态，``ACTIVE`` / ``DELISTED``。
        updated_at: 记录最后更新时间（UTC）。
    """

    __tablename__ = "stocks"
    __table_args__ = (
        UniqueConstraint("market", "code", name="uq_stocks_market_code"),
        Index("ix_stocks_name", "name"),
        Index("ix_stocks_pinyin", "pinyin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    market: Mapped[str] = mapped_column(String(16), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    pinyin: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    metrics: Mapped[list["DailyMetric"]] = relationship(
        back_populates="stock", cascade="all, delete-orphan", lazy="selectin"
    )


class DailyMetric(Base):
    """日频指标表：收盘价 / 复权收盘价 / PE(TTM) / PB(MRQ)。

    唯一索引: (stock_id, trade_date) —— 保证同股同日一条，写入可幂等 upsert。

    Attributes:
        id: 自增主键。
        stock_id: 外键 -> stocks.id。
        trade_date: 交易日（UTC 00:00 存储，仅日期部分有意义）。
        close_price: 不复权收盘价。
        adjusted_close: 复权收盘价（null 表示该数据源未提供或与 close 相同）。
        pe_ttm: 市盈率 TTM，亏损股可能为负或 null。
        pb_mrq: 市净率 MRQ。
        source: 数据来源标识（如 ``eastmoney`` / ``sample``）。
        is_sample: 是否为示例数据。
        created_at: 入库时间（UTC）。
    """

    __tablename__ = "daily_metrics"
    __table_args__ = (
        UniqueConstraint("stock_id", "trade_date", name="uq_daily_metrics_stock_date"),
        Index("ix_daily_metrics_stock_date", "stock_id", "trade_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), nullable=False)
    trade_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    close_price: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    adjusted_close: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    pe_ttm: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    pb_mrq: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    stock: Mapped[Stock] = relationship(back_populates="metrics")


class MetricsCoverage(Base):
    """已成功向上游取过数的请求窗口（缓存充分性判定的依据）。

    记的是**请求窗口**，不是返回数据的边界 —— 若记成后者，「只问了 3 年」会被
    永久固化成「该股最早只有 3 年数据」，缺陷被写进数据库且再也无法自愈。
    合并规则见 ``app/repository/coverage_repo.py`` 的 ``mark()``。

    Attributes:
        stock_id: 主键，同时是外键 -> stocks.id（每股一行）。
        start_date: 已取过数的窗口起点（含）。
        end_date: 已取过数的窗口终点（含）。
        updated_at: 记录最后更新时间（UTC）。
    """

    __tablename__ = "metrics_coverage"

    stock_id: Mapped[int] = mapped_column(
        ForeignKey("stocks.id", ondelete="CASCADE"), primary_key=True
    )
    start_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class SearchHistory(Base):
    """匿名搜索历史。

    索引: (client_id, searched_at)。
    去重键: (client_id, market, code) —— 同用户重复搜索同一标的只保留最新一条。

    Attributes:
        id: 自增主键。
        client_id: 前端生成的匿名 ID（UUID4，存 localStorage）。
        stock_id: 冗余外键，便于联表。
        market: 市场。
        code: 证券代码。
        name: 证券简称（冗余，避免联表）。
        searched_at: 搜索时间（UTC）。
    """

    __tablename__ = "search_histories"
    __table_args__ = (
        Index("ix_search_histories_client_time", "client_id", "searched_at"),
        UniqueConstraint("client_id", "market", "code", name="uq_search_hist_client_stock"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    stock_id: Mapped[Optional[int]] = mapped_column(ForeignKey("stocks.id", ondelete="SET NULL"), nullable=True)
    market: Mapped[str] = mapped_column(String(16), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    searched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class ValuationBandCache(Base):
    """估值带（P20/中位/P80）计算结果缓存。

    缓存键: (stock_id, metric, start_date, end_date, adjust, method,
             high_percentile, low_percentile)。
    命中条件完全一致时直接复用，避免重复拉取与重复计算。

    注: 与最初设计相比新增了 ``high_percentile`` / ``low_percentile`` 两列。
    原因: 分位点属于计算结果的定义域，若不纳入缓存键，
    同一区间用不同分位点查询会错误命中旧结果（返回错误数值）。
    该变更通过 ``migrations/002_band_cache_percentiles.sql`` 落地。

    Attributes:
        id: 自增主键。
        stock_id: 外键 -> stocks.id。
        metric: 指标，``PRICE`` / ``PE`` / ``PB``。
        start_date: 区间起（含）。
        end_date: 区间止（含）。
        adjust: 复权方式（PRICE 指标有效）。
        method: 算法，当前仅 ``QUANTILE``。
        high_percentile: 高分位点，默认 0.8。
        low_percentile: 低分位点，默认 0.2。
        high_value: 高分位计算结果。
        avg_value: 中位线（高低轨中点）计算结果。
        low_value: 低分位计算结果。
        sample_size: 参与计算的有效样本数。
        filtered_out: 被剔除的样本数。
        computed_at: 计算时间（UTC）。
    """

    __tablename__ = "valuation_bands_cache"
    __table_args__ = (
        UniqueConstraint(
            "stock_id", "metric", "start_date", "end_date", "adjust", "method",
            "high_percentile", "low_percentile",
            name="uq_bands_cache_key",
        ),
        Index("ix_bands_cache_stock", "stock_id", "metric"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    stock_id: Mapped[int] = mapped_column(ForeignKey("stocks.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(16), nullable=False)
    start_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    adjust: Mapped[str] = mapped_column(String(8), nullable=False, default="QFQ")
    method: Mapped[str] = mapped_column(String(16), nullable=False, default="QUANTILE")
    high_percentile: Mapped[str] = mapped_column(String(16), nullable=False, default="0.8")
    low_percentile: Mapped[str] = mapped_column(String(16), nullable=False, default="0.2")
    high_value: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    avg_value: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    low_value: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    filtered_out: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    computed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class Fund(Base):
    """基金档案。

    与 ``Stock`` 刻意分开：基金代码同为 6 位数字，与 A 股代码段会撞号，
    若混进 ``stocks`` 会污染搜索 / 图表 / 同业对比的每条既有链路。

    Attributes:
        code: 6 位基金代码，主键。
        name: 基金简称。
        pinyin: 拼音首字母（如 HXCZHH），用于搜索。
        pinyin_full: 全拼，用于搜索。
        category: 天天基金分类，如「混合型-灵活」「指数型-股票」。
    """

    __tablename__ = "funds"
    __table_args__ = (
        Index("ix_funds_name", "name"),
        Index("ix_funds_pinyin", "pinyin"),
    )

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    pinyin: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    pinyin_full: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    nav_rows: Mapped[list["FundNav"]] = relationship(
        "FundNav", back_populates="fund", cascade="all, delete-orphan"
    )


class FundNav(Base):
    """一只基金在某净值日期的三种口径净值。

    口径见 ``migrations/005_fund.sql``：单位净值会在分红日跳水，
    因此走势图默认用累计净值；复权净值由日增长率连乘还原，含红利再投资。

    Attributes:
        fund_code: 基金代码，联合主键之一。
        trade_date: 净值日期（UTC naive，00:00:00）。
        unit_nav: 单位净值。
        cumulative_nav: 累计净值。
        adjusted_nav: 复权净值。
        daily_growth: 日增长率（百分数，如 0.07 表示 +0.07%）。
    """

    __tablename__ = "fund_nav"
    __table_args__ = (Index("ix_fund_nav_date", "trade_date"),)

    fund_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("funds.code", ondelete="CASCADE"), primary_key=True
    )
    trade_date: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    unit_nav: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    cumulative_nav: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    adjusted_nav: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    daily_growth: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)

    fund: Mapped["Fund"] = relationship("Fund", back_populates="nav_rows")


class FundNavCoverage(Base):
    """基金净值缓存的「已回源窗口」。

    口径与 ``MetricsCoverage`` 完全一致：记录**请求窗口**而非返回数据边界。
    若记成后者，「只查过 3 年」会被永久固化成「该基金最早只有 3 年数据」，
    以后扩大区间就会静默截断（缺陷 #14 的成因）。

    Attributes:
        fund_code: 基金代码，主键。
        start_date: 已覆盖窗口起点。
        end_date: 已覆盖窗口终点。
    """

    __tablename__ = "fund_nav_coverage"

    fund_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("funds.code", ondelete="CASCADE"), primary_key=True
    )
    start_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    end_date: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class FundEventRow(Base):
    """基金分红 / 份额折算事件（F10 分红送配页，详见 ``022_fund_events.sql``）。

    为什么单独建表而不从净值差值反推:
      「累计净值 − 单位净值」只有在从未拆分/折算过的基金上才等于历史累计分红；
      份额分拆后累计净值是复权连续序列，与单位净值之差随净值每天波动，按差值
      增量推断会把每个上涨日都当成派现。事件必须来自数据源的明示记录。

    Attributes:
        fund_code: 基金代码，联合主键之一。
        event_date: 事件日（除息日或拆分折算日）。
        event_type: ``DIVIDEND`` 现金分红 / ``SPLIT`` 份额折算或分拆。
        value: 分红为每份现金（元）；拆分为 1 份折算后的份额数（1:2 记 2）。
    """

    __tablename__ = "fund_events"
    __table_args__ = (Index("ix_fund_events_code_date", "fund_code", "event_date"),)

    fund_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("funds.code", ondelete="CASCADE"), primary_key=True
    )
    event_date: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[Decimal] = mapped_column(DecimalText(6), nullable=False)


class FundProfileRow(Base):
    """基金档案卡缓存。

    用整段 JSON 存已校验的档案，避免上游字段增减时反复改表结构。
    详见 ``migrations/006_fund_profile.sql``。

    Attributes:
        fund_code: 基金代码，主键。
        payload: FundProfile 的 JSON（不含请求级的 fromCache）。
        updated_at: 最近一次回源时间。
    """

    __tablename__ = "fund_profiles"

    fund_code: Mapped[str] = mapped_column(
        String(16), ForeignKey("funds.code", ondelete="CASCADE"), primary_key=True
    )
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class FundSearchHistory(Base):
    """基金搜索历史（匿名 clientId 关联）。

    与股票 ``SearchHistory`` 分开：那张表带 stock_id 外键与 market 字段，
    语义是「证券」，基金塞进去会污染去重与统计口径。

    Attributes:
        client_id: 前端生成的匿名 ID（UUID4，存 localStorage）。
        code: 基金代码。
        name: 基金简称（冗余，避免联表）。
        category: 分类（冗余，展示用）。
        searched_at: 搜索时间（UTC）。
    """

    __tablename__ = "fund_search_histories"
    __table_args__ = (
        Index("ix_fund_search_hist_client_time", "client_id", "searched_at"),
        UniqueConstraint("client_id", "code", name="uq_fund_search_hist_client_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    searched_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class PriceDailyRow(Base):
    """已查询证券的日线收盘价本地积累。

    主键 (market, code, trade_date)，close 存十进制字符串。
    服务层做「本地覆盖足够就零网络、否则只增量补最近 500 根」的策略。
    详见 ``migrations/011_price_daily.sql``。

    Attributes:
        market: 市场（A_SHARE / HK）。
        code: 证券代码。
        trade_date: 交易日（ISO 字符串）。
        close: 收盘价（十进制字符串）。
    """

    __tablename__ = "price_daily"

    market: Mapped[str] = mapped_column(String(16), primary_key=True)
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    close: Mapped[str] = mapped_column(Text, nullable=False)


class DailyOhlcvRow(Base):
    """指数/个股日线 OHLCV 本地积累（大盘量能图用）。

    主键 (kind, code, trade_date)；volume 存**股**、amount 存**元**，
    均为十进制字符串。amount 可为空（腾讯源没有成交额），upsert 时用
    COALESCE 保留已有非空值，等东财恢复后自动补齐。
    详见 ``migrations/018_daily_ohlcv.sql``。

    Attributes:
        kind: ``INDEX`` 或 ``STOCK``。
        code: 指数 ``SH000001`` / 个股 ``600519``。
        trade_date: 交易日（ISO 字符串）。
        open/high/low/close: 点位/价格（十进制字符串）。
        volume: 成交量（股）。
        amount: 成交额（元），可能为空。
        source: 数据来源标识。
        updated_at: 最近一次写入时间。
    """

    __tablename__ = "daily_ohlcv"

    kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    open: Mapped[Optional[str]] = mapped_column(Text)
    high: Mapped[Optional[str]] = mapped_column(Text)
    low: Mapped[Optional[str]] = mapped_column(Text)
    close: Mapped[Optional[str]] = mapped_column(Text)
    volume: Mapped[Optional[str]] = mapped_column(Text)
    amount: Mapped[Optional[str]] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class MarketCache(Base):
    """市场级/慢变数据的通用 JSON 缓存（利率、分红等）。

    一张表 + key 前缀（``rates:treasury`` / ``dividend:600519``），
    TTL 由服务层控制。详见 ``migrations/010_market_cache.sql``。

    Attributes:
        cache_key: 缓存键。
        payload: JSON 字符串。
        updated_at: 最近一次回源时间。
    """

    __tablename__ = "market_cache"

    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class UserRow(Base):
    """管理员 / 一般用户账号（密码只存 PBKDF2 哈希）。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="USER")
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class VipUserRow(Base):
    """VIP 用户账号（详见 ``migrations/015_vip_ai.sql``）。

    与 ``UserRow`` **刻意分表**：账号体系分离后，管理员与 VIP 的登录链路、
    查询语句、令牌声明各不相同，任何一处被注入都拿不到另一张表的数据。

    Attributes:
        quota_total: 累计可用调用次数，-1 表示不限。
        quota_daily: 每日可用调用次数，-1 表示不限。
        quota_used: 累计已成功调用次数（上游失败会回退，不白扣）。
    """

    __tablename__ = "vip_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    quota_total: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    quota_daily: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    quota_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class AiProviderRow(Base):
    """管理员配置的大模型厂商（详见 ``migrations/016_ai_providers.sql``）。

    密钥只存密文（``api_key_enc``）与末四位提示（``api_key_hint``），
    明文仅存在于请求内存与出站请求头里，不落库、不回显、不写日志。

    Attributes:
        vendor: 厂商标识（aliyun / tencent / deepseek / bytedance / siliconflow ...）。
        base_url: OpenAI 兼容的根地址，不含 ``/chat/completions``。
        is_local: 本地部署（Ollama / vLLM / LM Studio），允许空密钥。
    """

    __tablename__ = "ai_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    api_key_hint: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_local: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    extra_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class VipModelRow(Base):
    """可分配给 VIP 的 AI 模型（模型 key 只能取本表的值）。

    ``model_key`` 是全局唯一的授权标识，``upstream_model`` 才是发给厂商的
    真实模型名；两者不同是因为不同厂商存在同名模型。
    """

    __tablename__ = "vip_models"

    model_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: 协议类型，目前统一 OpenAI 兼容
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="openai-compatible")
    #: 归属厂商配置 id（0 表示历史占位行，已于 016 清理）
    provider_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 上游真实模型名
    upstream_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    #: 上下文窗口（token），默认 128k
    context_window: Mapped[int] = mapped_column(Integer, nullable=False, default=131072)
    #: 思考强度 off / low / medium / high
    reasoning: Mapped[str] = mapped_column(String(16), nullable=False, default="off")
    #: 温度（十进制字符串，空表示不发送该参数）
    temperature: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    #: 最大输出 token（0 表示不发送该参数）
    max_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class VipUserModelRow(Base):
    """VIP 用户可用的模型范围（未授予任何模型时按「全部启用的模型」处理）。"""

    __tablename__ = "vip_user_models"

    vip_user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class VipAiCallRow(Base):
    """VIP 的 AI 调用流水（实时统计的唯一数据来源）。"""

    __tablename__ = "vip_ai_calls"
    __table_args__ = (Index("ix_vip_ai_calls_user_time", "vip_user_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vip_user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    model_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    prompt_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reply_chars: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class RoleModulePermissionRow(Base):
    """角色对模块的访问授权（只存显式改动，未配置默认允许）。"""

    __tablename__ = "role_module_permissions"

    role: Mapped[str] = mapped_column(String(16), primary_key=True)
    module_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class FeatureFlagRow(Base):
    """功能启停开关（全局，按 feature_key 唯一）。"""

    __tablename__ = "feature_flags"

    feature_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class DividendEventRow(Base):
    """长期保存的现金分红事件（详见 ``migrations/012_dividend_events.sql``）。

    ``market_cache.dividend:{code}`` 只作 24 小时新鲜度标记，事件明细在本表
    长期积累、回源 upsert，不删旧记录。

    Attributes:
        code: 证券代码（6 位）。
        ex_date: 除息日（ISO 字符串）。
        report_date: 分红所属报告期（ISO 字符串）。
        per_share: 每股税前现金分红（十进制字符串）。
        source: 数据来源标记。
    """

    __tablename__ = "dividend_events"
    __table_args__ = (Index("ix_dividend_events_code_ex", "code", "ex_date"),)

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    ex_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    report_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    per_share: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(
        String(64), nullable=False, default="eastmoney:RPT_SHAREBONUS_DET"
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class FinanceIndicatorCache(Base):
    """财报指标缓存（东财 F10 主要财务指标的原始记录）。

    存原始行而不是渲染结果：行业模板可能调整，换模板时无需重新回源；
    同时保留上游全部字段，便于以后补充新指标。详见 ``migrations/009_*.sql``。

    Attributes:
        code: 证券代码（A 股 6 位）。
        payload: ``FinanceCachePayload`` 的 JSON。
        updated_at: 最近一次回源时间。
    """

    __tablename__ = "finance_indicator_cache"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class IndexDaily(Base):
    """参考指数日线收盘价（智能定投用）。

    与 ``FundNav`` 分开：指数是市场基准，不是基金净值，混在一张表会让
    「按指数均线扣款」和「按基金净值均线扣款」两种策略的数据来源说不清。

    Attributes:
        index_code: 指数代码（HS300 / CSI500 / GEM）。
        trade_date: 交易日。
        close_price: 不复权收盘点位。
    """

    __tablename__ = "index_daily"
    __table_args__ = (Index("ix_index_daily_date", "trade_date"),)

    index_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[datetime] = mapped_column(DateTime, primary_key=True)
    close_price: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)


#: 备份配置（单行，id 恒为 1）与备份历史。详见 ``migrations/017_backup.sql``。
class BackupSettingRow(Base):
    """自动备份的开关、周期与目标位置（全表只保留一行）。

    Attributes:
        enabled: 是否开启自动备份。
        frequency: ``daily`` / ``weekly`` / ``monthly``。
        time_of_day: 触发时刻 ``HH:MM``（本地时区）。
        weekday: 每周触发日 1-7（周一为 1），仅 weekly 生效。
        day_of_month: 每月触发日 1-28，仅 monthly 生效（避开月末缺日）。
        retention: 本地保留份数，超出后删除最旧的。
        target_type: ``local`` / ``ftp`` / ``sftp`` / ``tftp`` / ``smb``。
        remote_password_enc: 远程密码密文（与厂商密钥同一套 secretbox）。
        include_config / include_db: 备份内容开关。
        db_scope: ``config`` 只备份配置类表，``all`` 备份全部表。
        last_run_at: 上次执行时间，调度器据此计算下次触发。
    """

    __tablename__ = "backup_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False, default="daily")
    time_of_day: Mapped[str] = mapped_column(String(5), nullable=False, default="02:00")
    weekday: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    day_of_month: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    retention: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False, default="local")
    local_dir: Mapped[str] = mapped_column(String(255), nullable=False, default="./backups")
    remote_host: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    remote_port: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    remote_user: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    remote_password_enc: Mapped[str] = mapped_column(Text, nullable=False, default="")
    remote_path: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    remote_secure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    include_config: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    include_db: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    db_scope: Mapped[str] = mapped_column(String(16), nullable=False, default="config")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    last_message: Mapped[str] = mapped_column(String(512), nullable=False, default="")


class BackupRecordRow(Base):
    """一次备份的执行结果（手动或自动）。

    Attributes:
        file_name: 备份包文件名（``affin-backup-YYYYmmdd-HHMMSS.zip``）。
        location: 实际落点（本地绝对路径或远端 URL/路径）。
        status: ``running`` / ``ok`` / ``failed``。
    """

    __tablename__ = "backup_records"
    __table_args__ = (Index("ix_backup_records_created", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    file_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False, default="local")
    location: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    message: Mapped[str] = mapped_column(String(512), nullable=False, default="")


class SectorBoardRow(Base):
    """申万二级板块维度表。

    把 ``stock_valuation_daily`` 逐行重复的板块名收敛为整型 id，供底板按
    id 分组/建索引，上千行交易日不再重复存中文名称。

    Attributes:
        id: 自增主键。
        name: 东财返回的原始 ``BOARD_NAME``（如 ``IT服务Ⅱ``、``半导体``）。
    """

    __tablename__ = "sector_board"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


class StockValuationDailyRow(Base):
    """全市场个股日估值（板块估值聚合的底座，紧凑结构）。

    数据源为东方财富 ``RPT_VALUEANALYSIS_DET``，一次按日期区间批量拉取，
    本地落库后可反复聚合，避免每次算板块都回源。

    为什么要存全市场:
        板块估值 = 成分股估值的截面聚合。若按板块分别回源，90 个行业会
        重复拉取同一批股票；按交易日拉全市场一次，所有板块共用，且天然
        带板块归属（``board_id``）作为归组依据。

    存储口径（方案 A 精简，2026-12-25）:
        - 板块名拆到 ``sector_board``，本表只存整型 ``board_id``；
        - ``pe_ttm`` / ``pb_mrq`` / ``total_mv`` 用 ``ScaledDecimal`` 落成
          定点整数（分别 6 / 6 / 2 位小数），读写仍是 Decimal，无浮点误差；
        - 不落 ``stock_name``（仅展示排错用）与逐行 ``updated_at``；
        - 主键 (code, trade_date) 与索引都走整型/短字段，SQLite 侧
          ``WITHOUT ROWID``，不再额外维护一份与表等大的自动主键索引。

    Attributes:
        code: 6 位 A 股代码。
        trade_date: 交易日 YYYY-MM-DD。
        board_id: 所属申万二级板块 id（``sector_board.id``）。
        pe_ttm: 滚动市盈率，亏损股为负。
        pb_mrq: 最新净资产市净率。
        total_mv: 总市值（元），加权估值用。
    """

    __tablename__ = "stock_valuation_daily"
    __table_args__ = (
        Index("ix_stock_valuation_date", "trade_date"),
        Index("ix_stock_valuation_board_date", "board_id", "trade_date"),
        # 与 023 迁移保持一致：复合主键表在 SQLite 上走 WITHOUT ROWID，
        # 省掉一份与表等大的隐藏主键索引；其他方言忽略该选项。
        {"sqlite_with_rowid": False},
    )

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    board_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sector_board.id"), nullable=False
    )
    pe_ttm: Mapped[Optional[Decimal]] = mapped_column(ScaledDecimal(scale=6), nullable=True)
    pb_mrq: Mapped[Optional[Decimal]] = mapped_column(ScaledDecimal(scale=6), nullable=True)
    total_mv: Mapped[Optional[Decimal]] = mapped_column(ScaledDecimal(scale=2), nullable=True)


class SectorCatalogRow(Base):
    """同花顺行业板块目录（二级模块「板块」的元数据）。

    板块指数历史落在 ``daily_ohlcv``（kind=SECTOR），估值日序列落在
    ``sector_valuation_daily``；本表只保存目录与缓存覆盖信息。

    口径说明：
        展示口径沿用同花顺 90 个行业（``code`` 即同花顺 881xxx），板块指数
        直接取同花顺行业指数；但同花顺不公开全量成分股，估值无法按它的
        成分算，因此 ``sw_boards`` 记录该行业对应的申万二级板块名（可多个，
        逗号分隔），由 ``stock_valuation_daily.board_name`` 归组聚合。

    Attributes:
        code: 同花顺行业代码，如 881121。
        name: 行业名称。
        sort_order: 同花顺列表顺序，前端按此稳定排序。
        sw_boards: 对应申万二级板块名，多个用英文逗号分隔；空串表示无对应。
        valuation_start / valuation_end: 估值序列已覆盖的日期范围。
        valuation_updated_at: 估值序列最近一次计算时间（UTC）。
        valuation_sample_size: 最近一次聚合的成分股数量。
        updated_at: 目录最近一次刷新时间（UTC）。
    """

    __tablename__ = "sector_catalog"

    code: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sw_boards: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    valuation_start: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    valuation_end: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    valuation_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    valuation_sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class SectorValuationDailyRow(Base):
    """板块估值日序列（平均/加权 PE、PB）。

    计算口径：
        - 平均 PE/PB：截面上只取正值做算术平均；
        - 加权 PE：Σ总市值 / Σ(总市值/PE)（等价于整体法，只纳入正 PE）；
        - 加权 PB：Σ总市值 / Σ(总市值/PB)（只纳入正 PB）。
    每个交易日只有一行，样本数写入 ``sample_size``，便于前端说明覆盖率。

    Attributes:
        sector_code: 行业代码。
        trade_date: 交易日 YYYY-MM-DD。
        avg_pe / avg_pb: 算术平均（只含正样本）。
        weighted_pe / weighted_pb: 市值加权（整体法）。
        sample_size: 当日参与计算的成分股数。
        source: 数据来源标识。
        updated_at: 最近一次计算时间（UTC）。
    """

    __tablename__ = "sector_valuation_daily"
    __table_args__ = (
        Index("ix_sector_valuation_sector_date", "sector_code", "trade_date"),
    )

    sector_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    avg_pe: Mapped[Optional[Decimal]] = mapped_column(DecimalText(6), nullable=True)
    avg_pb: Mapped[Optional[Decimal]] = mapped_column(DecimalText(6), nullable=True)
    weighted_pe: Mapped[Optional[Decimal]] = mapped_column(DecimalText(6), nullable=True)
    weighted_pb: Mapped[Optional[Decimal]] = mapped_column(DecimalText(6), nullable=True)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class IndexValuationDailyRow(Base):
    """指数日估值（PE / PB / 股息率），指数位置分析的底座。

    口径（两源分列，互不覆盖）:
        - ``pe_ttm`` 只来自中证官网滚动市盈率历史接口；
        - ``pb`` / ``dividend_yield`` 只来自中证官网当日估值快照，快照不含历史，
          因此这两列自启用之日起逐日累积，早期日期为空属正常；
        - 快照里的 ``pe`` 是静态市盈率，与 ``pe_ttm`` 不同源，不写入本表。

    Attributes:
        index_code: 指数代码，如 ``000300``。
        trade_date: 交易日 YYYY-MM-DD。
        pe_ttm: 滚动市盈率。
        pb: 市净率。
        dividend_yield: 股息率（百分数，不带 %）。
        source: 数据来源标识。
        updated_at: 最近一次写入时间（UTC）。
    """

    __tablename__ = "index_valuation_daily"
    __table_args__ = (Index("ix_index_valuation_date", "trade_date"),)

    index_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    pe_ttm: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    pb: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    dividend_yield: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class TreasuryYieldDailyRow(Base):
    """10 年期国债收益率日序列（股债利差的分母）。

    Attributes:
        trade_date: 交易日 YYYY-MM-DD。
        yield_10y: 10 年期国债收益率（百分数，不带 %）。
        source: 数据来源标识。
        updated_at: 最近一次写入时间（UTC）。
    """

    __tablename__ = "treasury_yield_daily"

    trade_date: Mapped[str] = mapped_column(String(10), primary_key=True)
    yield_10y: Mapped[Optional[Decimal]] = mapped_column(DecimalText(4), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


#: 便于测试与迁移脚本引用
ALL_TABLES = (
    Stock,
    DailyMetric,
    MetricsCoverage,
    SearchHistory,
    ValuationBandCache,
    Fund,
    FundNav,
    FundNavCoverage,
    FundEventRow,
    FundProfileRow,
    FundSearchHistory,
    FinanceIndicatorCache,
    MarketCache,
    DividendEventRow,
    UserRow,
    RoleModulePermissionRow,
    FeatureFlagRow,
    PriceDailyRow,
    DailyOhlcvRow,
    IndexDaily,
    SectorBoardRow,
    StockValuationDailyRow,
    SectorCatalogRow,
    SectorValuationDailyRow,
    IndexValuationDailyRow,
    TreasuryYieldDailyRow,
    AiProviderRow,
    VipUserRow,
    VipModelRow,
    VipUserModelRow,
    VipAiCallRow,
    BackupSettingRow,
    BackupRecordRow,
)

__all__ = [
    "Base",
    "Stock",
    "DailyMetric",
    "MetricsCoverage",
    "SearchHistory",
    "ValuationBandCache",
    "Fund",
    "FundNav",
    "FundNavCoverage",
    "FundEventRow",
    "FundProfileRow",
    "FundSearchHistory",
    "FinanceIndicatorCache",
    "MarketCache",
    "DividendEventRow",
    "UserRow",
    "RoleModulePermissionRow",
    "FeatureFlagRow",
    "PriceDailyRow",
    "DailyOhlcvRow",
    "IndexDaily",
    "SectorBoardRow",
    "StockValuationDailyRow",
    "SectorCatalogRow",
    "SectorValuationDailyRow",
    "IndexValuationDailyRow",
    "TreasuryYieldDailyRow",
    "AiProviderRow",
    "VipUserRow",
    "VipModelRow",
    "VipUserModelRow",
    "VipAiCallRow",
    "BackupSettingRow",
    "BackupRecordRow",
    "ALL_TABLES",
    "utcnow",
    "func",
]
