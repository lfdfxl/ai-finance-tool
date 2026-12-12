"""估值图表服务。

用途: 编排「标的解析 -> 缓存判定 -> 取数落库 -> 分位计算 -> 响应组装」全流程。
模块: service.chart_service
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: app.datasource.registry, app.repository.*, app.domain.valuation

缓存策略（「重复查询优先读缓存」）:
    1. stock 维度：stocks 表按 (market, code) 唯一，命中即复用。
    2. daily_metrics 维度：区间内已有行，且**同时**满足下面两条判据才视为缓存
       充分、不再请求上游；否则回源拉取并用 ``bulk_upsert`` 幂等合并
       （不覆盖已有有效值）：
         a) 末端到齐：最新一行**不早于**「该窗口应到的最新交易日」
            （``expected_last_trading_day``：取 min(end, today) 的前一日再回退到
            最近的周一至周五）。**不使用固定天数** —— 旧规则 ``end - 10 天``
            会把「缓存停在 10-20、用户查到 10-29」误判为新鲜，图表静默停更一周
            （2026-10-29 修）。唯一例外是节流窗口：若 ``metrics_coverage.updated_at``
            显示刚向上游校验过，则放过，避免节假日/停牌反复回源；
         b) 起点已覆盖：``metrics_coverage`` 记录的「已取过数的请求窗口」
            覆盖本次查询起点。
       只判 a) 会漏掉「先查 3 年、再改查 10 年」：既有缓存被判充分而不再回源，
       图表被静默截断在首次查询的起始日。行数少不等于数据缺 —— 也可能只是
       当初没问过那么早。补 b) 的代价是每次「扩大区间」回源一次，之后即恢复命中。
    3. valuation_bands_cache 维度：缓存键含 (start, end, adjust, method) 与
       两个分位点，全部一致才复用，避免跨区间/跨分位点误用。

**降级示例数据不得被缓存钉住**（重要）:
    上游全部不可用时，降级链会返回 ``is_sample=True`` 的示例数据并落库，
    用于让页面可解释地展示而非报错。但示例数据**不是行情**：
      - 若把它当作新鲜缓存，上游恢复后将永远命中示例数据，用户看到的是
        「缓存命中」而不是真实行情 —— 数据被静默伪造，属最严重的缺陷；
      - 因此只要区间内**存在**示例行（无论是全为示例还是与真实行混杂），
        即判定缓存不可信并强制回源；回源拿到真实数据后会清除区间内未被真实数据
        覆盖的示例行，上游恢复即自愈。真实值通过 ``bulk_upsert`` 覆盖示例值
        （仅在非 None 时覆盖），``is_sample`` 只会由 True 降为 False，不可逆。
    另外，回源成功写库后必须让估值带缓存失效：分位数是从 daily_metrics 算出来的，
    底层数据一旦变化（示例 -> 真实、或新增交易日），旧的分位结果就不再成立。
    该失效在 ``_fetch_and_store`` 中完成。

复权口径与估值口径的关系（重要）:
    - ``points.price`` 随 ``adjust`` 变化：QFQ/NONE/HFQ 分别取对应复权序列。
    - ``pe_ttm`` / ``pb_mrq`` **与复权无关**：估值由总市值与净利润/净资产决定，
      除权除息同时影响股价与股本，不改变 PE/PB。因此切换复权方式时，
      PE/PB 估值带不会变化，这是正确行为而非缺陷。

已知口径局限（诚实披露，不掩盖）:
    - daily_metrics 的 (stock_id, trade_date) 唯一键**未包含 adjust 维度**，
      因此该表的 ``close_price`` 固化为**不复权**价、``adjusted_close``
      固化为**前复权**价，两者都是与请求无关的权威口径。
      ``adjust=HFQ`` 的价格序列不写入该表（否则会污染前复权口径），
      改为每次回源获取；PE/PB 仍走缓存，估值带缓存键含 adjust，故分位计算
      不会跨复权口径串用。
    - 港股 PE/PB 公开数据仅有报告期粒度，图表上为非报告期空点，
      **不做任何插值或前向填充**。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.datasource.registry import ProviderRegistry
from app.domain.enums import (
    ADJUST_LABEL,
    DISCLAIMER,
    Adjust,
    BandMethod,
    Market,
    Metric,
)
from app.domain.models import DailyMetric, Stock, utcnow
from app.domain.valuation import (
    DEFAULT_IQR_K,
    DEFAULT_STRIDE,
    build_sample,
    compute_bands,
    compute_bands_normal,
    percentile_of,
    zscore,
)
from app.dto.chart import (
    BandCurve,
    BandSet,
    BandValues,
    ChartMeta,
    ChartPoint,
    ChartStockInfo,
    ValuationChartData,
    ValuationChartQuery,
)
from app.errors import DataSourceUnavailableError, NoDataError, StockNotFoundError
from app.repository.band_cache_repo import BandCacheRepository, policy_key
from app.repository.coverage_repo import MetricsCoverageRepository
from app.repository.metrics_repo import MetricsRepository
from app.repository.stock_repo import StockRepository

logger = logging.getLogger(__name__)

#: 回源节流窗口（分钟）。
#:
#: 末端「确实落后于应到交易日」时才会走到这里：若刚刚才向上游校验过，就不再重复回源。
#: 为什么需要：节假日、长期停牌时上游本就没有更新数据，没有节流会每次请求都打一次上游。
#: 15 分钟只影响「重复刷新」的代价，不影响正确性 —— 超过窗口必然重新校验。
CACHE_REVALIDATE_MINUTES = 15

#: 超过该点数时对响应做抽稀（等间隔），避免前端渲染卡顿
MAX_RESPONSE_POINTS = 2000

#: daily_metrics 中固化的权威复权口径
CANONICAL_ADJUST = Adjust.QFQ

#: 报告期稀疏序列的判定阈值：有值行占比低于该值即认为是报告期粒度
SPARSE_RATIO = 0.3


def expected_last_trading_day(end: date, today: date) -> date:
    """估算「该查询窗口末端应到的最新交易日」。

    不依赖交易日历（项目未引入），分两种情形：

    - ``end >= today``（用户要看"到现在"）：锚点取 ``today - 1 天``。
      当日 K 线要收盘后才完整，若要求「最新缓存行 >= 今天」，盘中每次打开
      页面都会回源，而当天数据本来还不存在。
    - ``end < today``（历史区间）：锚点就是 ``end``。
      **不能也减一天** —— 例如今天 10-29 而用户查到 10-21，缓存只到 10-20 时
      减一天会把 10-21 当作"不必有"，于是 10-21 的数据被静默吞掉。

    锚点若落在周末则回退到最近的周五。节假日/停牌会让估算比上游真实最新日更晚，
    此时由 ``_cache_is_fresh`` 的节流判据兜底，不会造成重复打上游。

    Args:
        end: 查询终点（用户可选未来日期）。
        today: 当前日期。

    Returns:
        估算出的应到最新交易日。
    """
    anchor = (today - timedelta(days=1)) if end >= today else end
    while anchor.weekday() >= 5:      # 5=周六 6=周日
        anchor -= timedelta(days=1)
    return anchor


class ChartService:
    """估值图表业务逻辑。

    Args:
        registry: 数据源注册表。
        settings: 配置对象。

    Example:
        >>> svc = ChartService(registry)  # doctest: +SKIP
    """

    def __init__(self, registry: ProviderRegistry, settings: Optional[Settings] = None) -> None:
        self.registry = registry
        self.settings = settings or get_settings()
        #: 进程内记录「上次回源时上游真实的最新交易日」：
        #: ``stock_id -> (upstream_latest, 当时的请求终点, 校验时刻)``。
        #: 用途见 ``_cache_is_fresh`` 的节流判据 —— 只有「问过、且当时上游就没有更新的数据、
        #: 且终点没变」才允许暂时不回源。不落库：重启后重新校验一次即可，代价可忽略。
        self._last_upstream: Dict[int, Tuple[date, date, datetime]] = {}

    # ------------------------------------------------------------------ 主流程

    def get_chart(
        self, session: Session, market: Market, code: str, query: ValuationChartQuery
    ) -> ValuationChartData:
        """获取估值图表数据。

        Args:
            session: ORM 会话（由调用方管理事务边界）。
            market: 市场。
            code: 证券代码。
            query: 已校验的查询参数。

        Returns:
            组装完成的 ``ValuationChartData``。

        Raises:
            StockNotFoundError: 本地与上游均无法解析该标的。
            NoDataError: 区间内无任何可用数据。
        """
        stock = self._resolve_stock(session, market, code)
        start_dt, end_dt = query.start_dt, query.end_dt

        metrics_repo = MetricsRepository(session)
        rows = list(metrics_repo.fetch_range(stock.id, start_dt, end_dt))
        coverage_repo = MetricsCoverageRepository(session)
        mark = self._last_upstream.get(stock.id)
        metrics_from_cache = (
            bool(rows)
            # 末端：最新行必须不早于「该窗口应到的最新交易日」（见 expected_last_trading_day）
            and self._cache_is_fresh(
                rows,
                query.end,
                upstream_latest=mark[0] if mark is not None else None,
                checked_end=mark[1] if mark is not None else None,
                checked_at=mark[2] if mark is not None else None,
            )
            # 起点：光看「末端新鲜」不够。区间被扩大时本地压根没有更早的行，
            # 必须再确认「这么早的区间我们确实问过上游」才敢不回源。
            and coverage_repo.covers_start(stock.id, start_dt)
            and not self._contains_fallback_rows(rows)
        )

        if not metrics_from_cache:
            rows = self._fetch_and_store(session, stock, query)
        if not rows:
            raise NoDataError(
                f"{stock.name}（{stock.code}）在 {query.start} ~ {query.end} 区间内无数据",
                detail={"market": market.value, "code": code},
            )

        requested_adjust = Adjust(query.adjust)
        hfq_series: Dict[date, Decimal] = {}
        if requested_adjust is Adjust.HFQ:
            # 后复权序列不落库（保护前复权口径），按需回源
            hfq_series = self._fetch_price_series(stock, query, Adjust.HFQ)

        points = self._build_points(rows, requested_adjust, hfq_series)

        band_repo = BandCacheRepository(session)
        bands, _bands_hit = self._resolve_bands(
            session, band_repo, stock, query, rows, hfq_series
        )

        # 股价 tab 画 PE Band 曲线：EPS 在每个财报期内恒定，曲线只在财报披露日
        # 台阶移动。水平分位线在趋势股上没有判别力（三年整段「低估」、后两年整段
        # 「高估」），曲线才能回答「现在这个 PE 倍数该值多少钱」。
        price_bands = _build_price_bands(points, bands.pe)

        meta = self._build_meta(stock, query, rows, hfq_series, price_bands is not None)
        # fromCache 表达的是「用户看到的价格/估值序列是否原样来自本地缓存、
        # 未向上游校验过」。此前把它写成 metrics_from_cache and bands_hit，
        # 会导致「行情确实是缓存里的旧数据、只是估值带重算了一次」时也显示「回源」，
        # 掩盖真正的缓存陈旧问题（2026-10-29 修）。bands_hit 仅影响估值带是否复用。
        meta.fromCache = bool(metrics_from_cache)

        return ValuationChartData(
            stock=ChartStockInfo(
                market=market, code=stock.code, name=stock.name, currency=stock.currency
            ),
            activeMetric=query.activeMetric,
            points=points,
            bands=bands,
            priceBands=price_bands,
            meta=meta,
            disclaimer=DISCLAIMER,
        )

    # ------------------------------------------------------------------ 标的解析

    def _resolve_stock(self, session: Session, market: Market, code: str) -> Stock:
        """解析标的：本地优先，未命中则回源搜索并落库。

        Args:
            session: ORM 会话。
            market: 市场。
            code: 证券代码。

        Returns:
            Stock 实例。

        Raises:
            StockNotFoundError: 标的确实不存在。
            DataSourceUnavailableError: 数据源全部不可用，无法判断标的是否存在。
        """
        repo = StockRepository(session)
        stock = repo.get_by_market_code(market.value, code)
        if stock is not None and stock.name:
            return stock

        hits, _warnings, any_available = self.registry.search(code, market, limit=20)
        exact = next((h for h in hits if h.code == code and h.market == market), None)
        if exact is None:
            if not any_available:
                # 数据源全挂时不能断言「该股票不存在」，否则会把故障误报成 404
                raise DataSourceUnavailableError(
                    "数据源暂时不可用，无法确认该证券信息，请稍后重试",
                    detail={"market": market.value, "code": code},
                )
            raise StockNotFoundError(
                f"未找到证券 {code}",
                detail={"market": market.value, "code": code, "candidates": len(hits)},
            )
        return repo.upsert(
            market=exact.market.value,
            code=exact.code,
            name=exact.name,
            currency=exact.currency,
            pinyin=exact.pinyin,
        )

    # ------------------------------------------------------------------ 缓存

    @staticmethod
    def _cache_is_fresh(
        rows: Sequence[DailyMetric],
        end: date,
        *,
        today: Optional[date] = None,
        upstream_latest: Optional[date] = None,
        checked_end: Optional[date] = None,
        checked_at: Optional[datetime] = None,
    ) -> bool:
        """判断本地缓存是否足够新鲜。

        判据：最新缓存交易日必须**不早于**「该窗口应到的最新交易日」
        （见 ``expected_last_trading_day``）。

        **为什么不能用固定天数**（2026-10-29 修）:
            旧规则是 ``latest >= end - 10 天``。用户在 10-29 选终点 10-29，
            而缓存只到 10-20 —— 差 9 天 < 10，被判「新鲜」直接命中缓存，
            图表停更 7 个交易日却毫无提示。同一缺陷对历史区间同样成立：
            先查 2026-08-25、再查 2026-09-01，会把 08-26~09-01 静默吞掉。
            固定天数本来只是想吸收周末/节假日，却连缺失的交易日一起吸收了。

        现在的规则把容忍度收敛到「最多一个自然日」（用于当日 K 线未收盘），
        其余情况一律回源。节假日/停牌导致估算偏乐观时，由下方三条节流条件
        （``upstream_latest`` + ``checked_end`` + ``checked_at``）兜底，避免重复打上游。

        **只负责区间末端**：起点是否覆盖由 ``metrics_coverage`` 判断（见模块顶部
        缓存策略第 2 条）。

        Args:
            rows: 区间内已缓存的行。
            end: 查询终点日期。
            today: 当前日期（默认取系统日期；测试可注入）。
            upstream_latest: 上次回源时上游真实的最新交易日。
            checked_end: 上次回源时的请求终点。
            checked_at: 上次回源时刻（UTC naive）。

        Returns:
            True 表示可直接使用缓存。
        """
        if not rows:
            return False
        latest_raw = max(r.trade_date for r in rows)
        # 模型列是 DateTime（datetime）；单测里也允许直接给 date，两种都兼容
        latest = latest_raw.date() if isinstance(latest_raw, datetime) else latest_raw
        expected = expected_last_trading_day(end, today or date.today())
        if latest >= expected:
            return True

        # 末端落后于「应到交易日」。仍有一个合法情形可以暂时不回源：
        #   ① 刚刚才向上游校验过（节流窗口内）；
        #   ② 那次校验拿到的上游最新日**就等于**当前缓存最新日
        #      → 说明上游此刻确实没有更新的数据（节假日/长期停牌），回源也是白跑；
        #   ③ 那次校验的**终点与本次相同**
        #      → 用户改了终点（例如把 10-20 改成 10-29）属于新问题，必须重新问。
        # 三条缺一不可。缺 ② 会把"缓存真的缺数据"也压住；缺 ③ 会让用户改终点后仍看到旧图。
        if (
            upstream_latest is not None
            and checked_at is not None
            and checked_end is not None
            and checked_end == end
            and latest >= upstream_latest
        ):
            elapsed = utcnow() - checked_at
            if elapsed < timedelta(minutes=CACHE_REVALIDATE_MINUTES):
                logger.info(
                    "缓存末端落后但同终点刚校验过且上游无更新，跳过回源 "
                    "latest=%s expected=%s upstream=%s elapsed=%.1fs",
                    latest, expected, upstream_latest, elapsed.total_seconds(),
                )
                return True
        return False

    @staticmethod
    def _contains_fallback_rows(rows: Sequence[DailyMetric]) -> bool:
        """区间内是否**存在**降级示例数据行。

        示例数据只在「上游全部不可用」时作为可解释的降级展示，绝不能被缓存长期钉住：
        否则上游恢复后仍会一直命中示例数据，把「缓存命中」当成真实行情展示。

        判据用「存在」而非「全部」：部分为真的区间同样不可信 —— 真实行与伪造行
        混在同一条折线上时，无法从图上分辨哪些点是编造的，因此必须回源，
        由 ``delete_sample_range`` 清掉未被真实数据覆盖的示例点后自愈。

        Args:
            rows: 区间内已缓存的行。

        Returns:
            True 表示区间内含示例数据，缓存必须视为失效。
        """
        return any(r.is_sample for r in rows)

    def _fetch_and_store(
        self, session: Session, stock: Stock, query: ValuationChartQuery
    ) -> List[DailyMetric]:
        """回源取数并按权威口径幂等落库，返回区间内的完整行集合。

        始终以 ``CANONICAL_ADJUST``（前复权）回源，使得
        ``close_price``（不复权）与 ``adjusted_close``（前复权）两个口径
        在任何请求下都保持稳定，不会因调用方传入不同 adjust 而被污染。

        真实数据成功回源时，还会清除区间内未被真实数据覆盖的示例行
        （见 ``MetricsRepository.delete_sample_range``），避免伪造点混入真实折线。

        同时登记 ``metrics_coverage``：缓存充分性判定必须知道「这个窗口问过没有」。
        只靠 ``daily_metrics`` 的行数无法区分「上游没有更早的数据」与「从来没问过
        更早的数据」，两者在库里长得一模一样（见模块顶部缓存策略第 2 条）。

        写入后若确实改变了底层数据（``affected > 0`` 或有示例行被清除），
        必须让该股票的估值带缓存失效：P20/P50/P80 是从 daily_metrics
        分位计算出来的派生量，底层数据一变（示例 -> 真实、新增交易日、修正值），
        旧结果立即不再成立。不做这一步会静默返回基于旧数据的估值线，
        是最隐蔽的一类错误。

        Args:
            session: ORM 会话。
            stock: 标的。
            query: 查询参数。

        Returns:
            合并后的 DailyMetric 列表（升序）。
        """
        market = Market(stock.market)
        result = self.registry.fetch_daily(
            market=market,
            code=stock.code,
            name=stock.name,
            start=query.start,
            end=query.end,
            adjust=CANONICAL_ADJUST,
        )
        metrics_repo = MetricsRepository(session)
        affected = metrics_repo.bulk_upsert(stock.id, result.rows)

        purged = 0
        # 判据取「本次确实写入了真实行」，而不是 provider 自报的 result.is_sample：
        # 数据本身才是唯一可信来源，避免上游标记不一致时误清或漏清。
        if any(not r.is_sample for r in result.rows):
            # 登记「该请求窗口已取过数」。登记的是**请求窗口**而非返回数据的边界，
            # 否则「只问了 3 年」会被固化成「该股最早只有 3 年数据」，缺陷写进库里。
            # 纯示例兜底不走这里（上游全挂拿回的是伪造行，不算问过）。
            MetricsCoverageRepository(session).mark(
                stock.id, query.start_dt, query.end_dt
            )
            # 记下「这次问到了哪里」：节流判据只看真实数据行，不看 provider 自报。
            real_dates = [r.trade_date for r in result.rows if not r.is_sample]
            if real_dates:
                latest_raw = max(real_dates)
                latest = (
                    latest_raw.date() if isinstance(latest_raw, datetime) else latest_raw
                )
                self._last_upstream[stock.id] = (latest, query.end, utcnow())
            # 真实数据已到达：清除区间内未被真实数据覆盖的示例行。
            # 典型场景：示例兜底时造出了「今天」的数据，而真实行情最新只到上一个交易日；
            # 若不清除，这些伪造点会以真实点的形态留在同一条折线上。
            purged = metrics_repo.delete_sample_range(
                stock.id, query.start_dt, query.end_dt
            )
        if affected > 0 or purged > 0:
            dropped = BandCacheRepository(session).invalidate(stock.id)
            logger.info(
                "回源改写底层数据，估值带缓存失效 code=%s affected=%d purged=%d dropped=%d",
                stock.code, affected, purged, dropped,
            )
        logger.info(
            "回源取数完成 code=%s provider=%s rows=%d upserted=%d purged_sample=%d",
            stock.code, result.provider, len(result.rows), affected, purged,
        )
        return list(metrics_repo.fetch_range(stock.id, query.start_dt, query.end_dt))

    def _fetch_price_series(
        self, stock: Stock, query: ValuationChartQuery, adjust: Adjust
    ) -> Dict[date, Decimal]:
        """按指定复权方式单独回源价格序列（不落库）。

        Args:
            stock: 标的。
            query: 查询参数。
            adjust: 复权方式。

        Returns:
            ``{交易日: 复权收盘价}``；回源失败时返回空字典并降级为缓存价。
        """
        try:
            result = self.registry.fetch_daily(
                market=Market(stock.market),
                code=stock.code,
                name=stock.name,
                start=query.start,
                end=query.end,
                adjust=adjust,
            )
        except Exception as exc:  # noqa: BLE001 - 降级而非中断
            logger.warning("回源复权序列失败 code=%s adjust=%s err=%s", stock.code, adjust, exc)
            return {}
        out: Dict[date, Decimal] = {}
        for row in result.rows:
            price = row.adjusted_close if row.adjusted_close is not None else row.close_price
            if price is not None:
                out[row.trade_date] = price
        return out

    # ------------------------------------------------------------------ 数据点

    def _build_points(
        self,
        rows: Sequence[DailyMetric],
        adjust: Adjust,
        hfq_series: Dict[date, Decimal],
    ) -> List[ChartPoint]:
        """把 ORM 行转换为图表数据点。

        Args:
            rows: 按日期升序的指标行。
            adjust: 请求的复权方式。
            hfq_series: 后复权价格序列（仅当 adjust=HFQ 时非空）。

        Returns:
            ChartPoint 列表；缺失字段保留 None（前端断线，不补零）。
        """
        points: list[ChartPoint] = []
        for r in rows:
            points.append(ChartPoint(
                date=r.trade_date.strftime("%Y-%m-%d"),
                price=_s(self._price_of(r, adjust, hfq_series)),
                pe=_s(r.pe_ttm),
                pb=_s(r.pb_mrq),
            ))
        return _thin(points, MAX_RESPONSE_POINTS)

    @staticmethod
    def _price_of(
        row: DailyMetric, adjust: Adjust, hfq_series: Dict[date, Decimal]
    ) -> Optional[Decimal]:
        """取某个数据点在指定复权口径下的价格。

        Args:
            row: 指标行。
            adjust: 复权方式。
            hfq_series: 后复权序列。

        Returns:
            Decimal 或 None（该口径下无数据时返回 None，不补零）。
        """
        if adjust is Adjust.NONE:
            return row.close_price
        if adjust is Adjust.QFQ:
            return row.adjusted_close if row.adjusted_close is not None else row.close_price
        # HFQ：仅在回源成功时给值，否则留空
        return hfq_series.get(row.trade_date.date())

    # ------------------------------------------------------------------ 估值带

    def _resolve_bands(
        self,
        session: Session,
        band_repo: BandCacheRepository,
        stock: Stock,
        query: ValuationChartQuery,
        rows: Sequence[DailyMetric],
        hfq_series: Dict[date, Decimal],
    ) -> Tuple[BandSet, bool]:
        """解析三个指标的估值带，优先命中缓存。

        Args:
            session: ORM 会话。
            band_repo: 估值带缓存仓储。
            stock: 标的。
            query: 查询参数。
            rows: 区间内的指标行。
            hfq_series: 后复权价格序列。

        Returns:
            ``(BandSet, 是否全部命中缓存)``。
        """
        method = BandMethod(query.bandMethod).value
        adjust = Adjust(query.adjust)

        series: Dict[str, List[Optional[Decimal]]] = {
            "price": [self._price_of(r, adjust, hfq_series) for r in rows],
            "pe": [r.pe_ttm for r in rows],
            "pb": [r.pb_mrq for r in rows],
        }

        out: Dict[str, BandValues] = {}
        all_hit = True
        for key, values in series.items():
            # 价格是趋势型序列：既不去极值也不抽样。IQR 会把牛市早期的低位当成
            # 极端值剔掉，分位会被系统性推高；PE/PB 才需要去极值与降自相关。
            drop_non_positive = key != "price"
            sample_kwargs = {
                "drop_non_positive": drop_non_positive,
                "iqr_k": None if key == "price" else DEFAULT_IQR_K,
                "stride": 1 if key == "price" else DEFAULT_STRIDE,
            }
            # 样本处理口径进缓存键：改默认步长/去极值倍数后，旧行不会被错误命中
            policy = policy_key(method, sample_kwargs["iqr_k"], sample_kwargs["stride"])
            metric = Metric(key.upper()).value

            hit = band_repo.get_band(
                stock.id,
                metric,
                query.start_dt,
                query.end_dt,
                adjust.value,
                policy,
                query.highPercentile,
                query.lowPercentile,
            )
            if hit is None:
                if method == BandMethod.NORMAL.value:
                    bands = compute_bands_normal(values, **sample_kwargs)
                else:
                    bands = compute_bands(
                        values,
                        high_percentile=query.highPercentile,
                        low_percentile=query.lowPercentile,
                        **sample_kwargs,
                    )
                band_repo.put(
                    stock_id=stock.id,
                    metric=metric,
                    start=query.start_dt,
                    end=query.end_dt,
                    adjust=adjust.value,
                    method=policy,
                    bands=bands,
                    high_percentile=query.highPercentile,
                    low_percentile=query.lowPercentile,
                )
                all_hit = False
            else:
                bands = hit

            # 当前分位与 z 值不进缓存表：它们只依赖「区间内最后一个有效值」，
            # 每次请求扫一遍样本即可，不值得为它们加两列并做迁移。
            sample, _ = build_sample(values, **sample_kwargs)
            current = next((v for v in reversed(values) if v is not None), None)
            if current is not None and drop_non_positive and current <= 0:
                # 亏损股的负 PE 没有分位含义，给 0% 会误导成「历史最低估」
                current, pct, z = None, None, None
            else:
                pct = percentile_of(current, sample)
                z = zscore(current, sample)

            out[key] = BandValues(
                high=_s(bands.high),
                avg=_s(bands.avg),
                low=_s(bands.low),
                sampleSize=bands.sample_size,
                filteredOut=bands.filtered_out,
                current=_s(current),
                currentPercentile=_s(pct),
                zScore=_s(z),
            )

        return BandSet(price=out["price"], pe=out["pe"], pb=out["pb"]), all_hit

    # ------------------------------------------------------------------ 元信息

    def _build_meta(
        self,
        stock: Stock,
        query: ValuationChartQuery,
        rows: Sequence[DailyMetric],
        hfq_series: Dict[date, Decimal],
        has_curve: bool,
    ) -> ChartMeta:
        """组装口径与来源元信息。"""
        adjust = Adjust(query.adjust)
        sources = _collect_sources(rows)

        return ChartMeta(
            adjust=adjust,
            adjustLabel=ADJUST_LABEL[adjust],
            bandMethod=BandMethod(query.bandMethod),
            highPercentile=str(query.highPercentile),
            lowPercentile=str(query.lowPercentile),
            peDefinition="TTM",
            pbDefinition="MRQ",
            priceField="adjusted_close" if adjust is not Adjust.NONE else "close_price",
            source=next(iter(sources.values()), "unknown"),
            sources=sources,
            isSample=any(r.is_sample for r in rows),
            peGranularity=_granularity(rows, "pe"),
            pbGranularity=_granularity(rows, "pb"),
            fromCache=False,
            tzOffsetMinutes=query.tzOffsetMinutes,
            dataDate=max((r.trade_date for r in rows)).strftime("%Y-%m-%d") if rows else None,
            bandNote=_band_note(BandMethod(query.bandMethod), len(rows), has_curve),
        )


# ---------------------------------------------------------------------- 工具


def _build_price_bands(
    points: Sequence[ChartPoint], pe_bands: BandValues
) -> Optional[BandCurve]:
    """把 PE 的区间分位换算成价格空间的三条曲线（PE Band）。

    定义: ``价格曲线_k(t) = 价格(t) × PE_k / PE(t)``，等价于 ``EPS(t) × PE_k``，
    其中 ``EPS(t) = 价格(t) / PE(t)``。

    为什么用这个形式而不是直接拿 EPS 乘: ``points.price`` 是**当前复权口径**的
    价格，而 PE 基于总市值、与复权无关。两者相除会把复权因子带进 EPS，再乘回去
    恰好抵消 —— 曲线因此与复权价格折线落在同一坐标系，除权日不会错位。

    为什么曲线会呈台阶: A 股 PE(TTM) 的分母在每个财报披露日整体替换，
    相邻交易日之间 EPS 恒定，曲线因此只在半年报 / 三季报 / 年报的公告日跳变。
    这是真实业绩变化，不是数据质量问题（已验证: 601318 的三次跳变精确对应
    2026 一季报 4-29、半年报 8-21、三季报 10-29，手算 TTM 与接口反推逐位吻合）。

    Args:
        points: 已排序（可能已抽稀）的数据点。
        pe_bands: PE 的区间分位（high/avg/low 即固定倍数）。

    Returns:
        三条曲线与所用倍数；PE 分位缺失或全部点无有效 PE 时返回 None。
    """
    multiples: Dict[str, Optional[Decimal]] = {
        "high": _dec(pe_bands.high),
        "avg": _dec(pe_bands.avg),
        "low": _dec(pe_bands.low),
    }
    if all(v is None for v in multiples.values()):
        return None

    curves: Dict[str, List[Optional[str]]] = {"high": [], "avg": [], "low": []}
    usable = 0
    for point in points:
        price = _dec(point.price)
        pe = _dec(point.pe)
        # 亏损股 PE 为负：EPS 为负，任何「合理估值倍数」都失去意义，断线处理
        if price is None or pe is None or pe <= 0:
            for kind in curves:
                curves[kind].append(None)
            continue
        usable += 1
        for kind, multiple in multiples.items():
            curves[kind].append(
                None if multiple is None else _s(price * multiple / pe)
            )

    if usable == 0:
        return None
    return BandCurve(
        high=curves["high"],
        avg=curves["avg"],
        low=curves["low"],
        peMultiples={k: _s(v) for k, v in multiples.items()},
    )


def _dec(value: Optional[str]) -> Optional[Decimal]:
    """字符串 -> Decimal；None 或无法解析时返回 None。"""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _band_note(method: BandMethod, days: int, has_curve: bool) -> str:
    """估值线口径说明。

    必须讲清三件事，否则用户会误读参考线：
        1. 参考区间就是图上所选区间，换区间参考线会变；
        2. 有 PE 数据时股价线是曲线（EPS×固定倍数），否则退回水平线，
           两者语义不同，说明必须与实际画法一致；
        3. 分位统计包含区间内后续数据，属事后回看，不是当时可见的信息。

    Args:
        method: 估值带算法。
        days: 参考区间的交易日数。
        has_curve: 是否下发了 PE Band 曲线（港股、全亏损标的没有）。
    """
    if method is BandMethod.NORMAL:
        return (
            f"参考区间即所选区间（{days} 个交易日）；"
            "三条线为区间均值与均值±1.5σ，样本每 5 个交易日取点、1.5 倍 IQR 去极值"
        )
    pe_part = "PE/PB 为区间分位水平线（每 5 个交易日取点、1.5 倍 IQR 去极值）"
    if has_curve:
        price_part = (
            "股价为 PE Band 曲线（各时点每股收益 × 区间 PE 的 P80/P50/P20，"
            "随财报台阶移动）"
        )
    else:
        price_part = "股价为区间分位水平线（逐日全样本，该标的无可用 PE 时序）"
    return (
        f"参考区间即所选区间（{days} 个交易日）；{price_part}，{pe_part}；"
        "分位含区间内后续数据，属事后回看"
    )


def _s(value: Optional[Decimal]) -> Optional[str]:
    """Decimal -> 字符串（保留 4 位小数），None 透传。

    以字符串下发，避免 JSON number -> IEEE754 双精度的二次精度损失。
    """
    if value is None:
        return None
    return str(value.quantize(Decimal("0.0001")))


def _thin(points: List[ChartPoint], limit: int) -> List[ChartPoint]:
    """等间隔抽稀，始终保留首尾点。

    Args:
        points: 原始点序列。
        limit: 目标上限。

    Returns:
        抽稀后的序列（未超限时原样返回）。
    """
    n = len(points)
    if n <= limit or limit < 2:
        return points
    step = (n - 1) / (limit - 1)
    out = [points[int(round(i * step))] for i in range(limit)]
    out[-1] = points[-1]
    return out


def _collect_sources(rows: Sequence[DailyMetric]) -> Dict[str, str]:
    """汇总各字段的实际来源标识。"""
    sources: Dict[str, str] = {}
    for r in rows:
        src = r.source or "unknown"
        for field, present in (
            ("price", r.close_price is not None or r.adjusted_close is not None),
            ("pe", r.pe_ttm is not None),
            ("pb", r.pb_mrq is not None),
        ):
            if present:
                sources.setdefault(field, src)
    return sources


def _granularity(rows: Sequence[DailyMetric], field: str) -> str:
    """判断某字段的数据粒度。

    Args:
        rows: 指标行。
        field: 字段名，``pe`` 或 ``pb``。

    Returns:
        - ``"UNAVAILABLE"``: 该字段全为空（数据源不提供）。
        - ``"REPORT_PERIOD"``: 有值行占比低于 ``SPARSE_RATIO``，非日频。
        - ``"DAILY"``: 日频。
    """
    total = len(rows)
    if total == 0:
        return "UNAVAILABLE"
    attr = "pe_ttm" if field == "pe" else "pb_mrq"
    filled = sum(1 for r in rows if getattr(r, attr) is not None)
    if filled == 0:
        return "UNAVAILABLE"
    if filled < total * SPARSE_RATIO:
        return "REPORT_PERIOD"
    return "DAILY"
