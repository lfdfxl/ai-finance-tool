"""基金搜索与净值走势服务。

用途: 编排「基金档案 -> 净值回源/缓存 -> 均线 -> 历史位置分位 -> 响应组装」。
模块: service.fund_service
作者: WorkBuddy
创建/更新时间: 2026-11-08

缓存策略（与股票 ChartService 同构，但有一处关键差异）:
    股票按请求窗口增量回源，必须额外记 metrics_coverage 来区分「上游没有更早
    数据」与「我们没问过更早数据」（缺陷 #14）。基金数据源一次就给**全历史**
    （pingzhongdata 净值序列从成立日到最新），不存在「只问了 3 年」的截断，
    覆盖判定简化为两件事：是否做过一次全量回源、末端是否新鲜。
    fund_nav_coverage 记的是**实际拿到的全历史边界**，不是请求窗口；
    这里记数据边界是诚实的，因为确实拿到了全部，与 004 的语境不同。

指标口径:
    - MA120 / MA250：业界「均线定投法」常用的两条。基于**全历史**计算，
      所以查询窗口开头也有正确均线值，不会前 250 个点没有线。
    - P80 / P50 / P20：当前净值口径在**查询窗口内**的分位数，
      复用 domain.valuation.compute_bands（线性插值、全程 Decimal）。
    - 当前位置分位：最新值在窗口样本里的 midrank 百分位，配合 P20/P80
      给出 LOW / MID / HIGH 三色位置标签。

    ⚠️ 三条水平线描述的是**净值相对自身历史的位置**，不是 PE/PB 估值。
    基金没有 PE/PB；指数基金的真实估值要看所跟踪指数的 PE/PB 分位，
    主动基金没有可靠估值锚。文案与免责声明都不得把「位置」说成「便宜/贵」。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.datasource.fund import FundDataProvider, FundDataSourceError
from app.domain import fund_category
from app.domain.models import Fund, FundNav
from app.domain.valuation import compute_bands
from app.dto.fund import (
    FUND_DISCLAIMER,
    MAX_POINTS,
    NAV_ADJUSTED,
    NAV_CUMULATIVE,
    NAV_UNIT,
    ZONE_LABEL,
    FundBandValues,
    FundHit,
    FundInfo,
    FundMeta,
    FundNavChartData,
    FundNavChartQuery,
    FundPoint,
    FundPosition,
    FundProfile,
    FundSearchQuery,
)
from app.errors import DataSourceUnavailableError, NoDataError
from app.repository.fund_repo import (
    FundEventRepository,
    FundNavCoverageRepository,
    FundNavRepository,
    FundProfileRepository,
    FundRepository,
    FundSearchHistoryRepository,
)
from app.repository.market_cache_repo import MarketCacheRepository

#: 净值口径中文名
NAV_TYPE_LABEL = {
    NAV_CUMULATIVE: "累计净值",
    NAV_UNIT: "单位净值",
    NAV_ADJUSTED: "复权净值",
}

#: 均线窗口（交易日）
MA_WINDOWS = (120, 250)
#: 基金净值 T+1 公布 + 周末/节假日，允许末端滞后这么多自然日
NAV_PUBLISH_LAG_DAYS = 4
#: 基金档案卡缓存时长（小时）：规模、经理、费率按报告期/季度更新，无需每次回源
PROFILE_TTL_HOURS = 24
#: 基金分红送配事件缓存时长（小时）：慢变历史事实，30 天内不重复回源
EVENT_TTL_HOURS = 24 * 30
#: 事件回源失败后的重试冷却（小时），避免上游故障时每次请求都卡在重试上
EVENT_FAIL_TTL_HOURS = 2
#: 基金搜索历史保留条数
FUND_HISTORY_LIMIT = 10
SOURCE_NAME = "tiantianfund:pingzhongdata"


def _beijing_today() -> date:
    """取北京时间今天（服务端可能跑在 UTC，不能直接用 date.today()）。"""
    return (datetime.now(timezone.utc) + timedelta(hours=8)).date()


def _fmt(value: Optional[Decimal]) -> Optional[str]:
    """Decimal -> 字符串下发；None 保持 None（前端断线，不补零）。"""
    return None if value is None else str(value)


def _nav_value(row: FundNav, nav_type: str) -> Optional[Decimal]:
    """按口径取一行净值。"""
    if nav_type == NAV_UNIT:
        return row.unit_nav
    if nav_type == NAV_ADJUSTED:
        return row.adjusted_nav
    return row.cumulative_nav


def _moving_averages(
    rows: Sequence[FundNav], nav_type: str
) -> Dict[datetime, Tuple[Optional[Decimal], Optional[Decimal]]]:
    """在全历史上算 MA120 / MA250。

    用滑动和（O(n)）而不是每个点重新切片求和；Decimal 全程参与，
    结果量化到 4 位。样本不足的起点返回 None，前端画断线而不是补零。

    Args:
        rows: 全历史净值行，按日期升序。
        nav_type: 净值口径。

    Returns:
        ``{净值日期: (ma120, ma250)}``。
    """
    values: List[Optional[Decimal]] = [_nav_value(r, nav_type) for r in rows]
    result: Dict[datetime, Tuple[Optional[Decimal], Optional[Decimal]]] = {}
    all_ma: Dict[int, Dict[int, Decimal]] = {w: {} for w in MA_WINDOWS}
    prefix_sums: List[Decimal] = [Decimal("0")]
    valid: List[bool] = []

    for i, value in enumerate(values):
        ok = value is not None
        valid.append(ok)
        step = value if ok else Decimal("0")
        prefix_sums.append(prefix_sums[-1] + step)
        for window in MA_WINDOWS:
            if i + 1 >= window and all(valid[i + 1 - window : i + 1]):
                total = prefix_sums[i + 1] - prefix_sums[i + 1 - window]
                all_ma[window][i] = (total / Decimal(window)).quantize(Decimal("0.0001"))

    for i, row in enumerate(rows):
        result[row.trade_date] = (all_ma[120].get(i), all_ma[250].get(i))
    return result


def _percentile_rank(values: Sequence[Decimal], latest: Decimal) -> Decimal:
    """最新值在样本中的 midrank 百分位（0~100）。"""
    n = len(values)
    if n == 0:
        return Decimal("0")
    below = sum(1 for v in values if v < latest)
    equal = sum(1 for v in values if v == latest)
    return ((Decimal(below) + Decimal(equal) / Decimal(2)) / Decimal(n) * Decimal(100)).quantize(
        Decimal("0.01")
    )


class FundService:
    """基金业务服务。

    Args:
        provider: 天天基金数据源。
    """

    def __init__(self, provider: FundDataProvider) -> None:
        self.provider = provider

    # ------------------------------------------------------------------ 搜索

    def search(self, session: Session, query: FundSearchQuery) -> Tuple[List[FundHit], List[str], int]:
        """基金模糊词搜索（可按分类限定）；上游不可用时降级到本地已缓存档案。

        Returns:
            ``(本页候选, 告警, 总命中数)``。总命中数用于提示用户「还有多少条没显示」，
            避免宽泛词（如「新能源」）只出 10 条却不说明还有 200 多条。
        """
        warnings: List[str] = []
        try:
            entries, total = self.provider.search_detail(
                query.q, query.limit, query.category
            )
        except FundDataSourceError as exc:
            warnings.append(f"基金清单暂不可用，已改用本地缓存：{exc}")
            local, total = FundRepository(session).search_local(
                query.q, query.limit, query.category
            )
            return (
                [FundHit(code=f.code, name=f.name, category=f.category, pinyin=f.pinyin) for f in local],
                warnings,
                total,
            )

        repo = FundRepository(session)
        hits: List[FundHit] = []
        for e in entries:
            # 只把命中的少量条目落库，避免一次性写 2.8 万行。
            repo.upsert(e.code, e.name, e.pinyin, e.pinyin_full, e.category)
            hits.append(
                FundHit(
                    code=e.code, name=e.name, category=e.category,
                    pinyin=e.pinyin, matchType=e.match_type,
                )
            )
        if not hits:
            warnings.append("未找到匹配的基金，试试更短的词或多个关键词，如「白酒 指数」「易方达 消费」")
        return hits, warnings, total

    # ---------------------------------------------------------------- 档案卡

    @staticmethod
    def categories() -> List[Dict[str, object]]:
        """分类树（前端下拉用）。

        口径集中在 ``app.domain.fund_category``，前后端不各写一份，
        避免「前端一个分类、后端另一个分类」的错位。
        """
        return fund_category.tree()

    def record_search(
        self, session: Session, client_id: str, code: str, name: str, category: str = ""
    ) -> None:
        """记录一次基金搜索（同一只基金只留最新一条，最多保留 10 条）。

        这里**显式提交**而不是等请求级事务结束：FastAPI 的 yield 依赖清理发生在
        响应发送之后，紧接着的「读历史」请求可能先于提交执行，导致刚写入的记录
        读不出来（实测会）。历史写入是单条 insert，提前提交没有副作用。
        """
        if not client_id or not code:
            return
        FundSearchHistoryRepository(session).record(
            client_id, code, name, category, keep_limit=FUND_HISTORY_LIMIT
        )
        session.commit()

    def list_history(self, session: Session, client_id: str, limit: int = FUND_HISTORY_LIMIT):
        """取最近的基金搜索历史（倒序）。"""
        if not client_id:
            return []
        return FundSearchHistoryRepository(session).list_recent(client_id, limit)

    def delete_history(self, session: Session, client_id: str, code: str) -> int:
        """删除一条基金搜索历史。

        显式提交，理由同 ``record_search``：避免随后的读历史读到删除前的快照。

        Args:
            session: ORM 会话。
            client_id: 匿名客户端 ID。
            code: 基金代码。

        Returns:
            删除行数（0 表示记录不存在）。
        """
        if not client_id or not code:
            return 0
        deleted = FundSearchHistoryRepository(session).delete_one(client_id, code)
        session.commit()
        return deleted

    # ---------------------------------------------------------------- 档案卡

    def get_profile(self, session: Session, code: str) -> FundProfile:
        """取基金档案卡（带本地缓存，24 小时内不重复下载 568KB 概况页）。

        Args:
            session: ORM 会话。
            code: 6 位基金代码。

        Returns:
            ``FundProfile``。

        Raises:
            DataSourceUnavailableError: 上游不可用且无缓存。
        """
        repo = FundProfileRepository(session)
        cached = repo.get(code)
        fresh = (
            cached is not None
            and (datetime.now(timezone.utc).replace(tzinfo=None) - cached[1]).total_seconds()
            < PROFILE_TTL_HOURS * 3600
        )

        if fresh and cached is not None:
            try:
                profile = FundProfile.model_validate_json(cached[0])
                profile.fromCache = True
                return profile
            except Exception:  # noqa: BLE001 - 缓存损坏时回源重建，不把异常抛给用户
                pass

        try:
            raw = self.provider.fetch_profile(code)
        except FundDataSourceError as exc:
            if cached is not None:
                try:
                    profile = FundProfile.model_validate_json(cached[0])
                    profile.fromCache = True
                    profile.warnings.append("上游刷新失败，展示的是本地缓存档案")
                    return profile
                except Exception:  # noqa: BLE001
                    pass
            raise DataSourceUnavailableError(
                f"基金档案暂不可用：{exc}", detail=str(exc)
            ) from exc

        fund = self._ensure_fund(session, code)
        profile = FundProfile(
            code=code,
            name=raw.name,
            category=raw.category or fund.category,
            inceptionDate=raw.inception_date,
            latestNavDate=raw.latest_nav_date,
            unitNav=raw.unit_nav,
            cumulativeNav=raw.cumulative_nav,
            dailyGrowth=raw.daily_growth,
            return1m=raw.return_1m,
            return3m=raw.return_3m,
            return6m=raw.return_6m,
            return1y=raw.return_1y,
            fundScale=raw.fund_scale,
            scaleAsOf=raw.scale_as_of,
            manager=raw.manager,
            managerStar=raw.manager_star,
            managerWorkTime=raw.manager_work_time,
            managerFundSize=raw.manager_fund_size,
            originalFee=raw.original_fee,
            currentFee=raw.current_fee,
            minPurchase=raw.min_purchase,
            stockRatio=raw.stock_ratio,
            bondRatio=raw.bond_ratio,
            cashRatio=raw.cash_ratio,
            institutionRatio=raw.institution_ratio,
            personalRatio=raw.personal_ratio,
            performanceScore=raw.performance_score,
            topHoldings=raw.top_holdings,
            warnings=list(raw.warnings),
        )
        # fromCache 是请求级状态，绝不能写进缓存（否则第二次永远返回 True）。
        repo.save(code, json.dumps(profile.model_dump(exclude={"fromCache"}), ensure_ascii=False))
        return profile

    # ------------------------------------------------------------ 分红送配事件

    def ensure_events(self, session: Session, code: str) -> List[str]:
        """确保基金分红/份额折算事件已缓存（F10 分红送配页，TTL 回源）。

        事件长期存 ``fund_events``，``market_cache`` 只作新鲜度标记。
        回源失败时：本地已有事件则沿用并告警；本地也没有则告警，由调用方
        退化为「无分红事件」，不能靠净值差值重新猜。

        Args:
            session: ORM 会话。
            code: 6 位基金代码。

        Returns:
            告警列表（空表示新鲜或刷新成功）。
        """
        cache = MarketCacheRepository(session)
        key = f"fund_events:{code}"
        if cache.get(key, EVENT_TTL_HOURS) is not None:
            return []
        fail_key = f"fund_events_fail:{code}"
        backoff = cache.get(fail_key, EVENT_FAIL_TTL_HOURS)
        if isinstance(backoff, dict) and backoff.get("warning"):
            return [str(backoff["warning"])]
        try:
            result = self.provider.fetch_events(code)
        except FundDataSourceError as exc:
            has_cached = bool(FundEventRepository(session).fetch_all(code))
            if has_cached:
                warning = f"基金分红送配数据刷新失败，沿用本地缓存：{exc}"
            else:
                warning = (
                    "基金分红送配数据暂不可用，现金分红方案暂按红利再投资口径计算："
                    + str(exc)
                )
            cache.put(fail_key, {"warning": warning})
            return [warning]
        if result.warnings:
            # 页面改版/解析失败时保留旧事件，不覆盖成空，也不打新鲜标记
            cache.put(fail_key, {"warning": "；".join(result.warnings)})
            return list(result.warnings)
        FundEventRepository(session).replace_all(code, result.events)
        cache.put(key, {"count": len(result.events)})
        cache.delete(fail_key)
        return []

    # ------------------------------------------------------------ 净值走势

    def _ensure_fund(self, session: Session, code: str) -> Fund:
        """确保基金档案存在；清单不可用时也允许用代码建最小档案。"""
        repo = FundRepository(session)
        fund = repo.get(code)
        if fund is not None:
            return fund
        try:
            for e in self.provider.fetch_catalog():
                if e.code == code:
                    return repo.upsert(e.code, e.name, e.pinyin, e.pinyin_full, e.category)
        except FundDataSourceError:
            pass
        return repo.upsert(code, code)

    def _is_fresh(self, latest: Optional[datetime], query: FundNavChartQuery) -> bool:
        """末端新鲜度：历史终点看覆盖，今天/未来看净值公布滞后。"""
        if latest is None:
            return False
        today = _beijing_today()
        if query.end >= today:
            return latest.date() >= today - timedelta(days=NAV_PUBLISH_LAG_DAYS)
        return latest.date() >= query.end

    def _sync(self, session: Session, code: str, query: FundNavChartQuery) -> Tuple[bool, List[str]]:
        """必要时回源一次全历史净值。

        Returns:
            ``(是否命中缓存, 告警列表)``。
        """
        nav_repo = FundNavRepository(session)
        coverage = FundNavCoverageRepository(session)
        latest = nav_repo.latest_date(code)
        has_full_history = coverage.get(code) is not None

        if has_full_history and self._is_fresh(latest, query):
            return True, []

        warnings: List[str] = []
        try:
            history = self.provider.fetch_nav_history(code)
        except FundDataSourceError as exc:
            if latest is None:
                raise DataSourceUnavailableError(
                    f"基金净值数据暂不可用：{exc}", detail=str(exc)
                ) from exc
            warnings.append(f"上游刷新失败，展示的是本地缓存数据：{exc}")
            return True, warnings

        if not history.rows:
            if latest is None:
                raise NoDataError(
                    "该基金没有可用的净值走势数据。" + "；".join(history.warnings),
                    detail=repr(history.warnings),
                )
            warnings.extend(history.warnings)
            return True, warnings

        fund = self._ensure_fund(session, code)
        if history.name and fund.name == code:
            fund.name = history.name
        nav_repo.bulk_upsert(code, history.rows)
        # 记全历史边界（不是请求窗口）：这里确实一次性拿到了全部，
        # 与 004「用部分数据边界冒充覆盖」的情形不同，不会造成静默截断。
        coverage.mark(code, history.rows[0][0], history.rows[-1][0])
        warnings.extend(history.warnings)
        return False, warnings

    def get_nav_chart(
        self, session: Session, code: str, query: FundNavChartQuery
    ) -> FundNavChartData:
        """组装净值走势图数据。

        Args:
            session: ORM 会话。
            code: 6 位基金代码。
            query: 区间、口径、分位参数。

        Returns:
            ``FundNavChartData``。

        Raises:
            InvalidParamError: 代码非法（由 controller 提前校验）。
            NoDataError: 上游无净值数据。
            DataSourceUnavailableError: 上游不可用且无本地缓存。
        """
        fund = self._ensure_fund(session, code)
        from_cache, warnings = self._sync(session, code, query)

        nav_repo = FundNavRepository(session)
        all_rows = nav_repo.fetch_all(code)
        if not all_rows:
            raise NoDataError("该基金暂无净值数据", detail=f"fund={code}")

        window = [
            r for r in all_rows if query.start_dt <= r.trade_date <= query.end_dt
        ]
        if len(window) > MAX_POINTS:
            step = len(window) / MAX_POINTS
            window = [window[int(i * step)] for i in range(MAX_POINTS)]
            warnings.append(f"数据点超过 {MAX_POINTS} 个，已等距抽稀（不改变端点）")

        ma_map = _moving_averages(all_rows, query.navType)
        points: List[FundPoint] = []
        values: List[Decimal] = []
        for row in window:
            value = _nav_value(row, query.navType)
            if value is not None:
                values.append(value)
            ma120, ma250 = ma_map.get(row.trade_date, (None, None))
            points.append(
                FundPoint(
                    date=row.trade_date.strftime("%Y-%m-%d"),
                    unit=_fmt(row.unit_nav),
                    cumulative=_fmt(row.cumulative_nav),
                    adjusted=_fmt(row.adjusted_nav),
                    ma120=_fmt(ma120),
                    ma250=_fmt(ma250),
                )
            )

        triple = compute_bands(
            values,
            high_percentile=query.highPercentile,
            low_percentile=query.lowPercentile,
            drop_non_positive=False,  # 净值恒正，不剔除任何样本
        )
        bands = FundBandValues(
            high=_fmt(triple.high),
            avg=_fmt(triple.avg),
            low=_fmt(triple.low),
            sampleSize=triple.sample_size,
            filteredOut=triple.filtered_out,
        )

        if values:
            latest_value = values[-1]
            pct = _percentile_rank(values, latest_value)
            low_cut = query.lowPercentile * Decimal(100)
            high_cut = query.highPercentile * Decimal(100)
            zone = "LOW" if pct <= low_cut else ("HIGH" if pct >= high_cut else "MID")
            position = FundPosition(
                currentPercentile=str(pct),
                zone=zone,
                zoneLabel=ZONE_LABEL[zone],
                latestValue=str(latest_value),
            )
        else:
            position = FundPosition()

        inception = all_rows[0].trade_date.strftime("%Y-%m-%d")
        data_date = all_rows[-1].trade_date.strftime("%Y-%m-%d")
        if query.start.isoformat() < inception:
            warnings.append(f"该基金成立于 {inception}，更早的区间没有净值数据")

        meta = FundMeta(
            navType=query.navType,
            navTypeLabel=NAV_TYPE_LABEL[query.navType],
            highPercentile=str(query.highPercentile),
            lowPercentile=str(query.lowPercentile),
            source=SOURCE_NAME,
            sources={
                "catalog": "eastmoney:fundcode_search.js",
                "nav": SOURCE_NAME,
                "ma": "derived:local",
                "bands": "derived:quantile",
            },
            fromCache=from_cache,
            start=query.start.isoformat(),
            end=query.end.isoformat(),
            pointCount=len(points),
            dataDate=data_date,
            inceptionDate=inception,
            warnings=warnings,
        )

        return FundNavChartData(
            fund=FundInfo(code=code, name=fund.name, category=fund.category),
            points=points,
            bands=bands,
            position=position,
            meta=meta,
            disclaimer=FUND_DISCLAIMER,
        )
