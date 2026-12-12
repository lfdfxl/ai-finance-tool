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

from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.domain.models import ValuationBandCache, utcnow
from app.domain.valuation import BandTriple

#: 口径指纹的分隔符。method 列存 ``quantile|v2|k1.5|s5`` 这种形式。
POLICY_SEP = "|"

#: 分位法口径版本。中位线由样本 P50 改为「高低轨中点」后必须进位：
#: 旧缓存行里存的仍是不等距的 P50，不换键就会继续吐给前端。
QUANTILE_VERSION = "v2"


def policy_key(method: str, iqr_k: object = None, stride: int = 1) -> str:
    """把「算法 + 样本处理口径」编码成缓存键。

    缓存表的 ``method`` 列本来就是键的一部分，把去极值倍数、抽样步长与
    算法版本也编进去，调整口径后旧行不会再被错误命中（否则只能靠再加一次清表迁移）。

    Args:
        method: ``QUANTILE`` / ``NORMAL``。
        iqr_k: 去极值倍数；None 表示不去极值。
        stride: 抽样步长，1 表示逐点。

    Returns:
        形如 ``"quantile|v2|k1.5|s5"`` 的键；默认口径下为 ``"quantile|v2"``，
        NORMAL 口径仍为 ``"normal"``（其算法未变）。
    """
    base = str(method).lower()
    if base == "quantile":
        base = f"{base}{POLICY_SEP}{QUANTILE_VERSION}"
    iqr = "-" if iqr_k is None else format(float(iqr_k), "g")
    step = max(1, int(stride))
    if iqr == "-" and step == 1:
        return base
    return f"{base}{POLICY_SEP}k{iqr}{POLICY_SEP}s{step}"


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
        key = {
            "stock_id": stock_id,
            "metric": metric,
            "start_date": start,
            "end_date": end,
            "adjust": adjust,
            "method": method,
            "high_percentile": hp,
            "low_percentile": lp,
        }
        values = {
            "high_value": bands.high,
            "avg_value": bands.avg,
            "low_value": bands.low,
            "sample_size": bands.sample_size,
            "filtered_out": bands.filtered_out,
            "computed_at": utcnow(),
        }
        # 并发下两个请求可能同时判定「未命中」并各自 INSERT，撞 uq_bands_cache_key。
        # 用原生 upsert 把「插入或更新」压成一条语句，避免 IntegrityError 冒到接口层。
        dialect = self.session.bind.dialect.name if self.session.bind is not None else ""
        row: Optional[Any] = None
        if dialect in ("sqlite", "postgresql"):
            factory = sqlite_insert if dialect == "sqlite" else pg_insert
            stmt = factory(ValuationBandCache).values(**key, **values)
            # 用列清单而不是 constraint 名：SQLite 的 ON CONFLICT 只认索引列组合，
            # 传 constraint= 会直接 TypeError。
            stmt = stmt.on_conflict_do_update(
                index_elements=list(key.keys()), set_=dict(values)
            )
            self.session.execute(stmt)
        elif dialect == "mysql":
            stmt = mysql_insert(ValuationBandCache).values(**key, **values)
            self.session.execute(stmt.on_duplicate_key_update(**values))
        else:
            row = self.get(stock_id, metric, start, end, adjust, method, hp, lp)
            if row is None:
                row = ValuationBandCache(**key)
                self.session.add(row)
            for name, value in values.items():
                setattr(row, name, value)
        self.session.flush()
        if row is None:
            row = self.get(stock_id, metric, start, end, adjust, method, hp, lp)
        return row

    def get_band(
        self,
        stock_id: int,
        metric: str,
        start: datetime,
        end: datetime,
        adjust: str,
        method: str,
        high_percentile: object = "0.8",
        low_percentile: object = "0.2",
    ) -> Optional[BandTriple]:
        """读取单个指标的缓存并直接转成 :class:`BandTriple`。

        三个指标的样本处理口径不同（价格逐点、PE/PB 抽样去极值），因此缓存键
        也不同，调用方按指标逐个查询而不是一次读三个。

        Args:
            stock_id: 股票主键。
            metric: 指标。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。
            method: 含口径指纹的算法键，见 :func:`policy_key`。
            high_percentile: 高分位点。
            low_percentile: 低分位点。

        Returns:
            命中时返回三元组，未命中返回 None。
        """
        row = self.get(
            stock_id, metric, start, end, adjust, method, high_percentile, low_percentile
        )
        if row is None:
            return None
        return BandTriple(
            high=row.high_value,
            avg=row.avg_value,
            low=row.low_value,
            sample_size=row.sample_size,
            filtered_out=row.filtered_out,
        )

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
