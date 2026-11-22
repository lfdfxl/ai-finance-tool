"""股息率 / 股债利差服务。

流程：取股价（不复权）→ 取已实施分红 → 按报告期归集年度股息率
     → 取国债与 SHIBOR → 对齐到交易日 → 算利差 → 统计与抽稀。

慢变数据全部落 SQLite：股价走 ``price_daily``（本地覆盖优先 + 增量补）；
分红事件长期存 ``dividend_events``，``market_cache.dividend:{code}`` 只保留
24 小时「已回源」标记；利率在 ``market_cache`` 里做全量积累 + 增量更新。
进程内不再放可重建的原始序列缓存，重启不影响取数成本。
"""

from __future__ import annotations

import logging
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
from app.repository.dividend_event_repo import DividendEventRepository
from app.repository.market_cache_repo import MarketCacheRepository
from app.repository.price_daily_repo import PriceDailyRepository
from app.repository.stock_repo import StockRepository
from app.service.chart_service import ChartService

logger = logging.getLogger(__name__)

MAX_POINTS = 900
TENOR_LABELS = TREASURY_LABELS


def _dump_series(series: List[RateSeries]) -> List[dict]:
    """序列化成可缓存的 JSON 结构。"""
    return [
        {"key": x.key, "label": x.label,
         "points": [[d.isoformat(), v] for d, v in x.points]}
        for x in series
    ]


def _merge_series(base: List[RateSeries], fresh: List[RateSeries]) -> List[RateSeries]:
    """把增量序列合并进历史序列：按 (期限, 日期) 去重，新值覆盖旧值。"""
    fresh_map = {x.key: dict(x.points) for x in fresh}
    out: List[RateSeries] = []
    for series in base:
        merged = dict(series.points)
        merged.update(fresh_map.get(series.key, {}))
        out.append(
            RateSeries(key=series.key, label=series.label, points=sorted(merged.items()))
        )
    return out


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

    def _load_price(
        self, session: Session, market: str, code: str, start: date, end: date
    ) -> Tuple[List[date], List[Optional[Decimal]], str, str]:
        """取收盘价序列：**本地库优先，增量更新**。

        1. 本地 price_daily 已覆盖 [start, 最近交易日] → 零网络直接用；
        2. 本地有历史但缺最新 → 只回源最近一小段，合并写回；
        3. 本地无数据或历史不够早 → 回源完整区间，写回。
        回源走数据源的「只取收盘价」轻量接口（三源轮询），
        估值图表那条链路要拉全历史 + PE/PB + 算分位，只在轻量接口整体失败时兜底。
        """
        repo = PriceDailyRepository(session)
        cache_repo = MarketCacheRepository(session)
        fresh_enough = date.today() - timedelta(days=3)  # 容错周末与节假日
        earliest, latest = repo.coverage(market, code)

        # 「已确认的历史下限」：上次回源后源能给到的最早日期。
        # 实测踩过的坑：新浪单次最多 2000 根（约 8 年），10 年区间的头部缺口
        # 永远补不上，如果不记住这个事实，每次请求都会为它回源 6 秒。
        floor_raw = cache_repo.get(f"price-floor:{market}:{code}", 24.0 * 365)
        floor = date.fromisoformat(floor_raw) if isinstance(floor_raw, str) else None
        head_covered = (
            earliest is not None
            and (
                earliest <= start
                or (floor is not None and earliest <= floor + timedelta(days=1))
            )
        )
        tail_ok = latest is not None and latest >= fresh_enough

        if head_covered and tail_ok:
            data = repo.load_range(market, code, start, end)
            if len(data) >= 30:
                days = sorted(data)
                stock = StockRepository(session).get_by_market_code(market, code)
                return (
                    days,
                    [data[d] for d in days],
                    (stock.name if stock else code),
                    "local-db",
                )

        # 回源区间：头部已确认够长（或确认过源上限）就只补「最新之后」的一小段；
        # 否则取完整区间
        fetch_start = start
        if head_covered and latest is not None:
            fetch_start = max(start, latest + timedelta(days=1))

        providers = getattr(self.registry, "providers", None)
        if callable(providers):
            providers = providers()
        providers = providers or []
        source = ""
        for provider in providers:
            fn = getattr(provider, "fetch_close_series", None)
            if fn is None:
                continue
            try:
                data = fn(Market(market), code, fetch_start, end)
            except Exception as exc:  # noqa: BLE001 - 单个源失败就换下一个
                logger.warning("轻量取价失败 provider=%s code=%s err=%s", provider, code, exc)
                continue
            if data:
                repo.upsert(market, code, data)
                session.commit()
                # 记录「源能给到的最早日期」：下次头部缺口不再反复回源
                new_earliest, _ = repo.coverage(market, code)
                if new_earliest is not None:
                    cache_repo.put(
                        f"price-floor:{market}:{code}", new_earliest.isoformat()
                    )
                    session.commit()
                source = getattr(provider, "last_price_source", "") or "unknown"
                break
        else:
            source = ""

        merged = repo.load_range(market, code, start, end)
        if len(merged) >= 30:
            days = sorted(merged)
            stock = StockRepository(session).get_by_market_code(market, code)
            return (
                days,
                [merged[d] for d in days],
                (stock.name if stock else code),
                (source or "local-db"),
            )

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
        return days2, closes2, name, "chart-service"

    def _cached_events(self, session: Session, code: str) -> List[DividendEvent]:
        """取分红事件：明细长期存 ``dividend_events``，24 小时标记控制是否回源。

        ``market_cache.dividend:{code}`` 仍写完整数组，原因有二：
          1. 老库的缓存可直接迁移进新表（下面 legacy 分支），不用强制回源；
          2. 24 小时内明确「已确认无分红」的股票，空数组也是有效结论，
             不该因为长期表为空就反复打上游。
        """
        cache_repo = MarketCacheRepository(session)
        event_repo = DividendEventRepository(session)
        key = f"dividend:{code}"
        cached = cache_repo.get(key, 24.0)

        if cached is not None:
            events = event_repo.load(code)
            if events:
                return events
            # 兼容 012 迁移前的数据：缓存里有明细但长期表还没有
            if isinstance(cached, list) and cached:
                try:
                    legacy = [
                        DividendEvent(
                            ex_date=date.fromisoformat(item["ex"]),
                            per_share=Decimal(item["ps"]),
                            report_date=date.fromisoformat(item["rp"]),
                        )
                        for item in cached
                    ]
                    event_repo.upsert(code, legacy)
                    session.commit()
                    return legacy
                except (KeyError, ValueError, TypeError):
                    pass  # 缓存结构变了，老老实实回源
            if isinstance(cached, list):
                return []  # 24 小时内已回源且确认没有分红

        events = self.dividend_provider.fetch_events(code)
        event_repo.upsert(code, events)
        cache_repo.put(key, [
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

        # 利率变化很慢（国债日频、SHIBOR 日频），因此本地做**全量积累 + 增量更新**：
        #   1. 缓存里已经有足够长的历史（覆盖 need_from）就直接用，不再看小时级 TTL；
        #   2. 只有当「缓存里的最新日期」早于最近交易日时，才回源——而且**只取最近 500 条**
        #      （约两个月）合并进缓存，不重新拉 10 年。
        # 效果：每天最多付一次 0.5 秒的增量成本，其余请求零网络开销。
        # 注意：这里不能用 run() 里的 start（不同作用域），按 years 自己算。
        need_from = date.today() - timedelta(days=366 * years + 30)
        fresh_enough = date.today() - timedelta(days=3)  # 容错周末与节假日

        def _parse(cached) -> List[RateSeries]:
            return [
                RateSeries(
                    key=s["key"], label=s["label"],
                    points=[(date.fromisoformat(d), float(v)) for d, v in s["points"]],
                )
                for s in cached
            ]

        def load(key: str, loader, rows: int, horizon: Optional[date] = None) -> List[RateSeries]:
            """取一条利率序列：历史靠缓存，只增量补最近的部分。

            Args:
                horizon: 该序列需要覆盖到的最早日期；默认用国债那种「按 years 回溯」。
                    SHIBOR 只用于快照与近期对照，传一个 400 天窗口即可 ——
                    否则它会因为「永远覆盖不到 10 年」而每次请求都回源 3000 条（实测 1~4 秒）。
            """
            need = horizon or need_from
            cached = repo.get(key, 24.0 * 365)  # 长 TTL，是否过期由「最新日期」决定
            if cached is not None:
                try:
                    series = _parse(cached)
                    earliest = min((x.points[0][0] for x in series if x.points), default=None)
                    latest = max((x.points[-1][0] for x in series if x.points), default=None)
                    if earliest is not None and latest is not None and earliest <= need:
                        if latest >= fresh_enough:
                            return series  # 历史够长、数据够新，直接用
                        # 增量：只补最近 500 条
                        fresh = loader(500)
                        merged = _merge_series(series, fresh)
                        repo.put(key, _dump_series(merged))
                        session.commit()
                        logger.info(
                            "利率增量更新 key=%s 原最新=%s 新增至 %s",
                            key, latest, max((x.points[-1][0] for x in merged if x.points), default=None),
                        )
                        return merged
                    rows = max(rows, 3000)  # 历史不够长，一次补满
                except (KeyError, ValueError, TypeError):
                    pass
            series = loader(rows)
            repo.put(key, _dump_series(series))
            session.commit()
            return series

        treasury_rows = min(3000, max(1000, (250 * years + 120)))
        treasury = load("rates:treasury", self.rate_provider.fetch_treasury, treasury_rows)
        shibor = load(
            "rates:shibor", self.rate_provider.fetch_shibor, 500,
            horizon=date.today() - timedelta(days=400),
        )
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
        days, closes, stock_name, price_source = self._load_price(session, market, code, start, end)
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
            priceSource=price_source,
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
