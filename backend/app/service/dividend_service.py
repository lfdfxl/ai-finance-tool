"""股息率 / 股债利差服务。

流程：取股价（不复权）→ 取已实施分红 → 算滚动 12 个月股息率
     → 取国债与 SHIBOR → 对齐到交易日 → 算利差 → 统计与抽稀。

利率是**全市场共享数据**，每次请求都回源要 4~5 秒，因此在进程内做 1 小时缓存。
缓存只存上游原始序列，不做任何加工，重建成本低，重启失效可以接受。
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.datasource.dividend import DividendDataProvider
from app.datasource.rate import (
    TREASURY_LABELS,
    TREASURY_TENORS,
    RateDataProvider,
    RateSeries,
    align_to_days,
)
from app.domain.dividend import (
    DividendEvent,
    build_spread_series,
    build_annual_dividend_series,
    build_yield_series,
    summarize,
)
from app.dto.chart import ValuationChartQuery
from app.dto.dividend import (
    DividendData,
    DividendMeta,
    DividendQuery,
    DividendSnapshot,
    DividendSummary,
    RateLine,
    SeriesPoint,
)
from app.domain.enums import Adjust, Market
from app.errors import InvalidParamError, NoDataError
from app.repository.market_cache_repo import MarketCacheRepository
from app.repository.stock_repo import StockRepository
from app.service.chart_service import ChartService

logger = logging.getLogger(__name__)

RATE_CACHE_TTL_SECONDS = 3600
MAX_POINTS = 900
TENOR_LABELS = TREASURY_LABELS


class _RateCache:
    """进程内利率缓存（TTL 1 小时）。"""

    def __init__(self) -> None:
        self._data: Optional[Tuple[float, List[RateSeries], List[RateSeries]]] = None

    def get(self) -> Optional[Tuple[List[RateSeries], List[RateSeries]]]:
        if self._data is None:
            return None
        stamp, treasury, shibor = self._data
        if time.time() - stamp > RATE_CACHE_TTL_SECONDS:
            return None
        return treasury, shibor

    def put(self, treasury: List[RateSeries], shibor: List[RateSeries]) -> None:
        self._data = (time.time(), treasury, shibor)


class DividendService:
    """股息率服务。

    Args:
        chart_service: 复用其日线取数（不复权价）。
        dividend_provider: 分红数据源。
        rate_provider: 利率数据源。
    """

    def __init__(
        self,
        chart_service: ChartService,
        dividend_provider: DividendDataProvider,
        rate_provider: RateDataProvider,
        registry=None,
    ) -> None:
        self.chart_service = chart_service
        self.dividend_provider = dividend_provider
        self.rate_provider = rate_provider
        self.registry = registry
        self._cache = _RateCache()

    def _load_price(
        self, session: Session, market: str, code: str, start: date, end: date
    ) -> Tuple[List[date], List[Optional[Decimal]], str]:
        """取收盘价序列。

        优先走数据源的「只取收盘价」轻量接口（腾讯 K 线，实测 0.2~0.3 秒）；
        估值图表那条链路要拉全历史 + PE/PB + 算分位，实测 20 秒以上，
        对股息率完全是浪费。轻量接口不可用时才回退到图表链路。
        """
        providers = getattr(self.registry, "providers", None)
        if callable(providers):
            providers = providers()
        providers = providers or []
        for provider in providers:
            fn = getattr(provider, "fetch_close_series", None)
            if fn is None:
                continue
            try:
                data = fn(Market(market), code, start, end)
            except Exception as exc:  # noqa: BLE001 - 单个源失败就换下一个
                logger.warning("轻量取价失败 provider=%s code=%s err=%s", provider, code, exc)
                continue
            if data:
                days = sorted(data)
                stock = StockRepository(session).get_by_market_code(market, code)
                return days, [data[d] for d in days], (stock.name if stock else code)

        chart = self.chart_service.get_chart(
            session, Market(market), code,
            ValuationChartQuery(
                start=start.isoformat(), end=end.isoformat(),
                adjust=Adjust.NONE, activeMetric="PRICE",
            ),
        )
        days2: List[date] = []
        closes2: List[Optional[Decimal]] = []
        for point in chart.points:
            try:
                day = date.fromisoformat(point.date)
            except ValueError:
                continue
            days2.append(day)
            closes2.append(Decimal(point.price) if point.price not in (None, "") else None)
        name = getattr(getattr(chart, "stock", None), "name", None) or code
        return days2, closes2, name

    def _cached_events(self, session: Session, code: str):
        """取分红事件：24 小时落库缓存（回源一次 3 秒+，换股票时不该重复付这个代价）。"""
        repo = MarketCacheRepository(session)
        key = f"dividend:{code}"
        cached = repo.get(key, 24.0)
        if cached is not None:
            try:
                return [
                    DividendEvent(
                        ex_date=date.fromisoformat(item["ex"]),
                        per_share=Decimal(item["ps"]),
                        report_date=date.fromisoformat(item["rp"]),
                    )
                    for item in cached
                ]
            except (KeyError, ValueError, TypeError):
                pass  # 缓存结构变了，老老实实回源
        events = self.dividend_provider.fetch_events(code)
        repo.put(key, [
            {"ex": e.ex_date.isoformat(), "ps": str(e.per_share), "rp": e.report_date.isoformat()}
            for e in events
        ])
        session.commit()
        return events

    def _rates(
        self, session: Session, warnings: List[str], years: int
    ) -> Tuple[List[RateSeries], List[RateSeries]]:
        """取国债与 SHIBOR，落库缓存 1 小时。

        取数量按回看区间收敛：3 年只需要约 750 个交易日，没必要每次都翻 6 页取 10 年。
        SHIBOR 只用于快照与近期对照，固定取 500 条（约两个月）即可。
        """
        repo = MarketCacheRepository(session)

        # 需要覆盖到的最早日期（多留 30 天余量，避免边界差一天又要回源）。
        # 注意：这里不能用 run() 里的 start（不同作用域），按 years 自己算。
        need_from = date.today() - timedelta(days=366 * years + 30)

        def load(key: str, loader, rows: int) -> List[RateSeries]:
            """取一条利率序列：缓存**必须覆盖到 need_from** 才能直接用。

            曾经踩过的坑：缓存只存了「首次请求那次的区间」（比如 3 年），
            之后用户选 10 年也会命中这个短缓存，图表永远只能看到 3 年 ——
            表现为「国债利率只有 2023 年之后的数据」。
            """
            cached = repo.get(key, 1.0)
            if cached is not None:
                try:
                    series = [
                        RateSeries(
                            key=s["key"], label=s["label"],
                            points=[(date.fromisoformat(d), float(v)) for d, v in s["points"]],
                        )
                        for s in cached
                    ]
                    earliest = min(
                        (x.points[0][0] for x in series if x.points), default=None
                    )
                    if earliest is not None and earliest <= need_from:
                        return series
                    logger.info(
                        "利率缓存只覆盖到 %s，不足以覆盖 %s，回源更长区间", earliest, need_from
                    )
                    rows = max(rows, 3000)  # 取满，把缓存一次补到位
                except (KeyError, ValueError, TypeError):
                    pass
            series = loader(rows)
            repo.put(key, [
                {"key": x.key, "label": x.label,
                 "points": [[d.isoformat(), v] for d, v in x.points]}
                for x in series
            ])
            session.commit()
            return series

        treasury_rows = min(3000, max(1000, (250 * years + 120)))
        treasury = load("rates:treasury", self.rate_provider.fetch_treasury, treasury_rows)
        shibor = load("rates:shibor", self.rate_provider.fetch_shibor, 500)
        if not treasury:
            warnings.append("国债收益率暂不可用，利差无法计算")
        if not shibor:
            warnings.append("SHIBOR 暂不可用，资金利率不展示")
        return treasury, shibor

    def run(self, session: Session, market: str, code: str, query: DividendQuery) -> DividendData:
        """计算股息率与股债利差。"""
        if market == "HK":
            raise InvalidParamError("股息率模块目前只覆盖 A 股，港股暂不支持", detail=f"code={code}")
        warnings: List[str] = []

        end = date.today()
        start = date(end.year - query.years, end.month, min(end.day, 28))
        days, closes, stock_name = self._load_price(session, market, code, start, end)
        if len(days) < 30:
            raise NoDataError("区间内交易日不足，无法计算股息率", detail=f"days={len(days)}")

        events = self._cached_events(session, code)
        if not events:
            warnings.append("该股票在数据源中没有已实施的现金分红记录，股息率恒为 0")
        annual = build_annual_dividend_series(days, events)
        if events and any(v is None for v in annual):
            warnings.append(
                "区间起点早于第一个年报除息日，开头一段没有可比年度，股息率显示为空（不是 0）"
            )
        yields = build_yield_series(days, closes, annual)

        treasury, shibor = self._rates(session, warnings, query.years)
        aligned: Dict[str, List[Optional[Decimal]]] = {}
        for series in list(treasury) + list(shibor):
            mapping = align_to_days(series, days)
            aligned[series.key] = [
                (Decimal(str(v)) if v is not None else None) for v in (mapping.get(d) for d in days)
            ]

        tenor = query.tenor
        tenor_values = aligned.get(tenor)
        if tenor_values is None:
            raise NoDataError(f"缺少 {TENOR_LABELS.get(tenor, tenor)} 数据，无法计算利差")
        spread = build_spread_series(yields, tenor_values)

        latest_idx = len(days) - 1
        snap = DividendSnapshot(
            date=days[latest_idx].isoformat(),
            dividendYield=self._s(yields[latest_idx]),
            price=self._s(closes[latest_idx]),
            treasury=self._s(tenor_values[latest_idx]),
            treasuryTenor=tenor,
            spread=self._s(spread[latest_idx]),
            yieldPercentile=self._s(summarize(yields)["percentile"]),
            spreadPercentile=self._s(summarize(spread)["percentile"]),
            shiborOn=self._s((aligned.get("ON") or [None])[latest_idx]),
            shibor1W=self._s((aligned.get("1W") or [None])[latest_idx]),
        )
        y_stats = summarize(yields)
        s_stats = summarize(spread)
        summary = DividendSummary(
            yieldAverage=self._s(y_stats["average"]), yieldMin=self._s(y_stats["min"]),
            yieldMax=self._s(y_stats["max"]), spreadAverage=self._s(s_stats["average"]),
            spreadMin=self._s(s_stats["min"]), spreadMax=self._s(s_stats["max"]),
        )

        step = max(1, len(days) // MAX_POINTS)
        idx = list(range(0, len(days), step))
        if idx[-1] != latest_idx:
            idx.append(latest_idx)

        def line(key: str, label: str, values: Sequence[Optional[Decimal]]) -> RateLine:
            return RateLine(
                key=key, label=label,
                points=[SeriesPoint(date=days[i].isoformat(), value=self._s(values[i])) for i in idx],
            )

        rates: List[RateLine] = [
            line(s.key, s.label, aligned[s.key])
            for s in treasury if s.key in aligned
        ]
        rates.extend(
            line(s.key, s.label, aligned[s.key]) for s in shibor if s.key in aligned
        )

        latest_event = events[-1] if events else None
        meta = DividendMeta(
            code=code,
            name=stock_name,
            market=market,
            start=days[0].isoformat(),
            end=days[latest_idx].isoformat(),
            tradeDays=len(days),
            tenor=tenor,
            tenorLabel=TENOR_LABELS.get(tenor, tenor),
            exDividendCount=sum(1 for e in events if e.ex_date >= start),
            latestExDate=latest_event.ex_date.isoformat() if latest_event else None,
            ttmDividendPerShare=self._s(annual[latest_idx]),
            sources={
                "price": "eastmoney:不復权日线",
                "dividend": "eastmoney:RPT_SHAREBONUS_DET",
                "treasury": "eastmoney:RPTA_WEB_TREASURYYIELD",
                "shibor": "eastmoney:RPT_IMP_INTRESTRATEN(Shibor人民币)",
            },
            warnings=warnings,
        )

        return DividendData(
            meta=meta,
            price=line("price", "收盘价", closes),
            dividendYield=line("dividendYield", "股息率", yields),
            rates=rates,
            spread=line("spread", f"股息率 − {TENOR_LABELS.get(tenor, tenor)}", spread),
            snapshot=snap,
            summary=summary,
        )

    @staticmethod
    def _s(value: Optional[Decimal]) -> Optional[str]:
        return None if value is None else str(value)
