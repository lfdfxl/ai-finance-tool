"""估值带缓存仓储。

用途: 封装 valuation_bands_cache 表的读写，避免重复计算与重复拉取。
模块: repository.band_cache_repo
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: sqlalchemy, app.domain.models, app.domain.valuation

缓存键（八元组）:
    (stock_id, metric, start_date, end_date, adjust, method,
     high_percentile, low_percentile)
其中 ``high_percentile`` / ``low_percentile`` 为 002 迁移新增。
**分位点必须参与缓存键**：否则同一区间用不同分位点查询会错误复用旧结果，
静默返回错误数值。

失效契约（重要）:
    估值带是 daily_metrics 的**派生量**，缓存键里不含底层数据本身。
    因此调用方在回源改写底层数据后（``bulk_upsert`` 返回 ``affected > 0``）必须调用
    :meth:`BandCacheRepository.invalidate`，否则会继续返回基于旧数据的分位数。
    该失效由 ``ChartService._fetch_and_store`` 负责触发。
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.models import ValuationBandCache, utcnow
from app.domain.valuation import BandTriple


def _pkey(value: object) -> str:
    """把分位点规范化为缓存键字符串（Decimal/str/float 统一）。

    Args:
        value: 分位点，如 ``Decimal("0.8")`` / ``"0.8"`` / ``0.8``。

    Returns:
        规范化字符串，如 ``"0.8"``。
    """
    from decimal import Decimal

    d = value if isinstance(value, Decimal) else Decimal(str(value))
    # 归一化：去掉多余的尾随零，保证 0.80 与 0.8 命中同一缓存
    normalized = d.normalize()
    return format(normalized, "f")


class BandCacheRepository:
    """``valuation_bands_cache`` 表数据访问对象。

    Args:
        session: ORM 会话。
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get(
        self,
        stock_id: int,
        metric: str,
        start: datetime,
        end: datetime,
        adjust: str,
        method: str,
        high_percentile: object = "0.8",
        low_percentile: object = "0.2",
    ) -> Optional[ValuationBandCache]:
        """读取缓存行。

        Args:
            stock_id: 股票主键。
            metric: 指标。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。
            method: 算法。
            high_percentile: 高分位点。
            low_percentile: 低分位点。

        Returns:
            命中的缓存行或 None。
        """
        stmt = select(ValuationBandCache).where(
            ValuationBandCache.stock_id == stock_id,
            ValuationBandCache.metric == metric,
            ValuationBandCache.start_date == start,
            ValuationBandCache.end_date == end,
            ValuationBandCache.adjust == adjust,
            ValuationBandCache.method == method,
            ValuationBandCache.high_percentile == _pkey(high_percentile),
            ValuationBandCache.low_percentile == _pkey(low_percentile),
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def put(
        self,
        stock_id: int,
        metric: str,
        start: datetime,
        end: datetime,
        adjust: str,
        method: str,
        bands: BandTriple,
        high_percentile: object = "0.8",
        low_percentile: object = "0.2",
    ) -> ValuationBandCache:
        """写入或刷新缓存（幂等）。

        Args:
            stock_id: 股票主键。
            metric: 指标。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。
            method: 算法。
            bands: 计算结果。
            high_percentile: 高分位点。
            low_percentile: 低分位点。

        Returns:
            持久化后的缓存行。
        """
        hp, lp = _pkey(high_percentile), _pkey(low_percentile)
        row = self.get(stock_id, metric, start, end, adjust, method, hp, lp)
        if row is None:
            row = ValuationBandCache(
                stock_id=stock_id,
                metric=metric,
                start_date=start,
                end_date=end,
                adjust=adjust,
                method=method,
                high_percentile=hp,
                low_percentile=lp,
            )
            self.session.add(row)
        row.high_value = bands.high
        row.avg_value = bands.avg
        row.low_value = bands.low
        row.sample_size = bands.sample_size
        row.filtered_out = bands.filtered_out
        row.computed_at = utcnow()
        self.session.flush()
        return row

    def load_all(
        self,
        stock_id: int,
        start: datetime,
        end: datetime,
        adjust: str,
        method: str,
        high_percentile: object = "0.8",
        low_percentile: object = "0.2",
    ) -> Dict[str, BandTriple]:
        """一次性读取三个指标的缓存。

        Args:
            stock_id: 股票主键。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。
            method: 算法。
            high_percentile: 高分位点。
            low_percentile: 低分位点。

        Returns:
            ``{指标小写名: BandTriple}``，缺失的指标不出现在结果中。
        """
        stmt = select(ValuationBandCache).where(
            ValuationBandCache.stock_id == stock_id,
            ValuationBandCache.start_date == start,
            ValuationBandCache.end_date == end,
            ValuationBandCache.adjust == adjust,
            ValuationBandCache.method == method,
            ValuationBandCache.high_percentile == _pkey(high_percentile),
            ValuationBandCache.low_percentile == _pkey(low_percentile),
        )
        out: Dict[str, BandTriple] = {}
        for row in self.session.execute(stmt).scalars().all():
            out[row.metric.lower()] = BandTriple(
                high=row.high_value,
                avg=row.avg_value,
                low=row.low_value,
                sample_size=row.sample_size,
                filtered_out=row.filtered_out,
            )
        return out

    def invalidate(self, stock_id: int) -> int:
        """清除某只股票的全部缓存（数据刷新后调用）。

        Args:
            stock_id: 股票主键。

        Returns:
            删除行数。
        """
        result = self.session.execute(
            delete(ValuationBandCache).where(ValuationBandCache.stock_id == stock_id)
        )
        self.session.flush()
        return int(result.rowcount or 0)
