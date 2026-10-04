"""SQLAlchemy ORM 模型（数据模型定义）。

用途: 定义 stocks / daily_metrics / metrics_coverage / search_histories /
      valuation_bands_cache / data_sources 六张表。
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
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.db.types import DecimalText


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
    """估值带（P20/P50/P80）计算结果缓存。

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
        avg_value: 中分位（P50）计算结果。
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


class DataSource(Base):
    """数据源登记表（合规档案：来源、授权、启用状态）。

    Attributes:
        id: 自增主键。
        name: 数据源名称。
        type: 类型，``OFFICIAL`` / ``PUBLIC_API`` / ``SAMPLE``。
        base_url: 基地址。
        license_note: 授权/许可说明。
        enabled: 是否启用。
    """

    __tablename__ = "data_sources"
    __table_args__ = (UniqueConstraint("name", name="uq_data_sources_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    base_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    license_note: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


#: 便于测试与迁移脚本引用
ALL_TABLES = (
    Stock,
    DailyMetric,
    MetricsCoverage,
    SearchHistory,
    ValuationBandCache,
    DataSource,
)

__all__ = [
    "Base",
    "Stock",
    "DailyMetric",
    "MetricsCoverage",
    "SearchHistory",
    "ValuationBandCache",
    "DataSource",
    "ALL_TABLES",
    "utcnow",
    "func",
]
