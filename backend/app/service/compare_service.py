"""基金对比服务：取数（复用净值/指数缓存）→ 跑纯计算引擎 → 组装响应。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.datasource.index import INDEXES, IndexDataProvider, IndexDataSourceError
from app.domain.compare import CompareFund, compare
from app.dto.compare import (
    CompareMeta,
    CompareMetricDto,
    ComparePoint,
    CompareSeries,
    FundCompareData,
    FundCompareQuery,
)
from app.dto.fund import FundNavChartQuery
from app.errors import NoDataError
from app.repository.fund_repo import FundNavRepository, FundRepository
from app.repository.index_repo import IndexDailyRepository
from app.service.fund_service import FundService

#: 折线配色（与前端 dca/constants.js 的 PALETTE 保持一致的色系）
PALETTE = ("#2563eb", "#e0962f", "#8a63d2", "#1c9a55")
BENCHMARK_COLOR = "#9aa6b5"
_INDEX_LAG_DAYS = 4


def _s(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else str(value)


class FundCompareService:
    """基金对比服务。

    Args:
        fund_service: 复用其净值回源/缓存链路。
        index_provider: 基准指数日线数据源。
    """

    def __init__(self, fund_service: FundService, index_provider: IndexDataProvider) -> None:
        self.fund_service = fund_service
        self.index_provider = index_provider

    def _load_fund(self, session: Session, code: str, start: date, end: date) -> CompareFund:
        # 复用既有图表接口的回源逻辑（会写全历史净值缓存），再读全历史。
        self.fund_service.get_nav_chart(
            session, code, FundNavChartQuery(start=start, end=end)
        )
        rows = FundNavRepository(session).fetch_all(code)
        fund = FundRepository(session).get(code)
        points: List[Tuple[date, Decimal]] = []
        for row in rows:
            value = row.adjusted_nav
            if value is None or value <= 0:
                value = row.cumulative_nav
            if value is None or value <= 0:
                value = row.unit_nav
            if value is None or value <= 0:
                continue
            points.append((row.trade_date.date(), value))
        if not points:
            raise NoDataError(f"基金 {code} 暂无净值数据", detail=f"fund={code}")
        return CompareFund(
            code=code,
            name=(fund.name if fund else code),
            category=(fund.category if fund else ""),
            points=points,
        )

    def _load_benchmark(self, session: Session, code: str, end: date) -> Tuple[Optional[CompareFund], List[str]]:
        repo = IndexDailyRepository(session)
        rows = repo.fetch_range(code)
        latest = repo.latest_date(code)
        if not rows or latest is None or latest.date() < end - timedelta(days=_INDEX_LAG_DAYS):
            try:
                history = self.index_provider.fetch_history(code)
                repo.bulk_upsert(code, [(r.trade_date, r.close) for r in history])
                rows = repo.fetch_range(code)
            except IndexDataSourceError as exc:
                if not rows:
                    return None, [f"基准指数暂不可用，已跳过：{exc}"]
                return (
                    CompareFund(code, INDEXES[code]["name"], "", [(r.trade_date.date(), r.close_price) for r in rows if r.close_price]),
                    [f"基准指数刷新失败，使用本地缓存：{exc}"],
                )
        points = [(r.trade_date.date(), r.close_price) for r in rows if r.close_price]
        return CompareFund(code, INDEXES[code]["name"], "", points), []

    def run(self, session: Session, query: FundCompareQuery) -> FundCompareData:
        """执行对比。"""
        end = query.end or date.today()
        start = query.start or date(
            end.year - (query.years or 3), end.month, min(end.day, 28)
        )
        end = min(end, date.today())

        funds = [self._load_fund(session, code, start, end) for code in query.codes]
        warnings: List[str] = []

        benchmark_fund: Optional[CompareFund] = None
        if query.benchmark != "NONE":
            benchmark_fund, bm_warnings = self._load_benchmark(session, query.benchmark, end)
            warnings.extend(bm_warnings)

        outcome = compare(funds, benchmark_fund, start, end)
        warnings.extend(outcome.warnings)

        name_by_code = {f.code: f.name for f in funds}
        category_by_code = {f.code: f.category for f in funds}
        series: List[CompareSeries] = []
        for idx, code in enumerate(query.codes):
            pts = outcome.series.get(code) or []
            series.append(
                CompareSeries(
                    code=code,
                    name=name_by_code.get(code, code),
                    category=category_by_code.get(code, ""),
                    color=PALETTE[idx % len(PALETTE)],
                    points=[ComparePoint(date=d.isoformat(), value=str(v)) for d, v in pts],
                )
            )
        if "__benchmark__" in outcome.series:
            pts = outcome.series["__benchmark__"]
            series.append(
                CompareSeries(
                    code="__benchmark__",
                    name=benchmark_fund.name if benchmark_fund else "基准",
                    category="宽基基准",
                    color=BENCHMARK_COLOR,
                    points=[ComparePoint(date=d.isoformat(), value=str(v)) for d, v in pts],
                    isBenchmark=True,
                )
            )

        metrics = [
            CompareMetricDto(
                code=m.code,
                name=name_by_code.get(m.code, m.code),
                totalReturn=str(m.total_return),
                annualized=_s(m.annualized),
                maxDrawdown=str(m.max_drawdown),
                volatility=_s(m.volatility),
                sharpe=_s(m.sharpe),
                positiveDays=_s(m.positive_days),
                stage={k: _s(v) for k, v in m.stage.items()},
            )
            for m in outcome.metrics
        ]
        correlation = {
            code: [_s(v) for v in row]
            for code, row in zip([m.code for m in outcome.metrics], outcome.correlation)
        }

        meta = CompareMeta(
            start=outcome.start.isoformat(),
            end=outcome.end.isoformat(),
            requestedStart=start.isoformat(),
            commonDays=len(outcome.common_days),
            benchmark=query.benchmark,
            warnings=warnings,
        )
        return FundCompareData(
            meta=meta, series=series, metrics=metrics, correlation=correlation
        )
