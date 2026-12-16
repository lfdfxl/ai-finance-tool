"""模拟定投服务：取数、同步、跑引擎、组装响应。"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.datasource.index import INDEXES, IndexDataProvider, IndexDataSourceError
from app.domain.dca import (
    DIV_CASH,
    DcaPlan,
    DcaResult,
    IndexPoint,
    NavPoint,
    asset_state,
    cash_benchmark,
    robustness,
    run_plan,
    thin_curve,
)
from app.dto.dca import (
    AssetState,
    CashBenchmark,
    DcaBacktestData,
    DcaBacktestQuery,
    DcaComparison,
    DcaCurvePoint,
    DcaMeta,
    DcaPlanResult,
    DcaRobustResult,
)
from app.domain.fund_event import EVENT_DIVIDEND, EVENT_SPLIT
from app.dto.fund import FundNavChartQuery
from app.errors import NoDataError
from app.repository.fund_repo import (
    FundEventRepository,
    FundNavRepository,
    FundRepository,
)
from app.repository.index_repo import IndexDailyRepository
from app.service.fund_service import FundService

_WEEK_NAMES = ("一", "二", "三", "四", "五")
_FREQ_LABEL = {
    "DAILY": "每日", "WEEKLY": "每周", "BIWEEKLY": "每两周",
    "MONTHLY": "每月", "LUMP_SUM": "期初一次性",
}
_INDEX_LAG_DAYS = 4


def _s(value: Optional[Decimal]) -> Optional[str]:
    return None if value is None else str(value)


def _auto_label(plan: DcaPlan) -> str:
    freq = _FREQ_LABEL.get(plan.frequency, plan.frequency)
    if plan.frequency in ("WEEKLY", "BIWEEKLY"):
        freq += "周" + _WEEK_NAMES[max(0, min(4, plan.weekday))]
    elif plan.frequency == "MONTHLY":
        freq += str(plan.day_of_month) + "号"
    if plan.strategy == "FIXED":
        strategy = "定额"
    elif plan.strategy == "MA_INDEX":
        name = INDEXES.get(plan.index_code, {}).get("name", plan.index_code)
        strategy = f"慧定投({name}/{plan.ma_window}日线)"
    elif plan.strategy == "DRAWDOWN":
        strategy = "回撤加仓"
    else:
        strategy = f"净值均线({plan.ma_window}日线)"
    label = f"{freq} · {strategy}"
    if plan.dividend_mode == DIV_CASH:
        label += " · 现金分红"
    return label


class DcaService:
    """模拟定投回测服务。

    Args:
        fund_service: 复用其净值缓存逻辑，避免重复实现回源与新鲜度判定。
        index_provider: 参考指数日线数据源。
    """

    def __init__(self, fund_service: FundService, index_provider: IndexDataProvider) -> None:
        self.fund_service = fund_service
        self.index_provider = index_provider

    def _load_nav(self, session: Session, code: str, query: DcaBacktestQuery) -> Tuple[List[NavPoint], List[str]]:
        """确保净值与分红送配事件已回源，返回全历史计价序列。

        计价口径用 **adjusted_nav**（复权净值，含红利再投资）；缺失时依次
        退到累计净值、单位净值，并在 warnings 中如实标注。

        现金分红口径的每份派现与份额折算比例**只取 F10 分红送配事件**，
        不再从「累计净值 − 单位净值」的差值反推：该差值只在从未拆分/折算
        的基金上等于累计分红，拆分后随单位净值每天波动，会把上涨日误判为
        派现（现金分红收益虚高数倍）。
        """
        warnings: List[str] = []
        # 复用 FundService 的缓存/回源链路（会写入全历史）。
        self.fund_service.get_nav_chart(
            session,
            code,
            FundNavChartQuery(start=query.start, end=query.end),
        )
        rows = FundNavRepository(session).fetch_all(code)
        if not rows:
            raise NoDataError("该基金暂无净值数据，无法回测", detail=f"fund={code}")

        warnings.extend(self.fund_service.ensure_events(session, code))
        dividends: Dict[date, Decimal] = {}
        splits: Dict[date, Decimal] = {}
        for event in FundEventRepository(session).fetch_all(code):
            if event.kind == EVENT_DIVIDEND:
                dividends[event.day] = dividends.get(event.day, Decimal("0")) + event.value
            elif event.kind == EVENT_SPLIT:
                splits[event.day] = event.value

        used_field: Dict[str, int] = {}
        points: List[NavPoint] = []
        for row in rows:
            value = row.adjusted_nav
            field = "adjusted_nav"
            if value is None or value <= 0:
                value, field = row.cumulative_nav, "cumulative_nav"
            if value is None or value <= 0:
                value, field = row.unit_nav, "unit_nav"
            if value is None or value <= 0:
                continue
            used_field[field] = used_field.get(field, 0) + 1

            day = row.trade_date.date()
            points.append(
                NavPoint(
                    day=day,
                    value=value,
                    unit=row.unit_nav,
                    dividend=dividends.get(day, Decimal("0")),
                    split_ratio=splits.get(day, Decimal("1")),
                )
            )
        if len(used_field) > 1 or "adjusted_nav" not in used_field:
            warnings.append(
                "部分日期缺少复权净值，已退用累计/单位净值；"
                "分红密集的基金可能低估收益，详见 meta.navField"
            )
        return points, warnings

    def _load_index(self, session: Session, code: str, end: date) -> Tuple[List[IndexPoint], List[str]]:
        """确保指数日线已缓存并返回全序列；上游失败时退化为空并告警。"""
        repo = IndexDailyRepository(session)
        rows = repo.fetch_range(code)
        latest = repo.latest_date(code)
        fresh = latest is not None and latest.date() >= end - timedelta(days=_INDEX_LAG_DAYS)
        if not fresh:
            try:
                history = self.index_provider.fetch_history(code)
                repo.bulk_upsert(code, [(r.trade_date, r.close) for r in history])
                rows = repo.fetch_range(code)
            except IndexDataSourceError as exc:
                if rows:
                    return (
                        [IndexPoint(day=r.trade_date.date(), close=r.close_price) for r in rows if r.close_price],
                        [f"指数 {code} 刷新失败，使用本地缓存：{exc}"],
                    )
                return [], [f"指数 {code} 数据不可用，智能策略已退化为定额：{exc}"]
        return [
            IndexPoint(day=r.trade_date.date(), close=r.close_price)
            for r in rows if r.close_price is not None
        ], []

    @staticmethod
    def _to_domain(p) -> DcaPlan:
        return DcaPlan(
            id=p.id,
            label=p.label or "",
            frequency=p.frequency,
            strategy=p.strategy,
            base_amount=p.baseAmount,
            weekday=p.weekday,
            day_of_month=p.dayOfMonth,
            index_code=p.indexCode,
            ma_window=p.maWindow,
            intensity=p.intensity,
            dividend_mode=p.dividendMode,
        )

    @staticmethod
    def _to_dto(result: DcaResult) -> DcaPlanResult:
        return DcaPlanResult(
            id=result.plan_id,
            label=result.label,
            frequency=result.frequency,
            strategy=result.strategy,
            invested=str(result.invested),
            finalValue=str(result.final_value),
            profit=str(result.profit),
            returnRate=str(result.return_rate),
            annualized=_s(result.annualized),
            maxDrawdown=str(result.max_drawdown),
            contributions=result.contributions,
            avgAmount=str(result.avg_amount),
            minAmount=str(result.min_amount),
            maxAmount=str(result.max_amount),
            dividendCash=str(result.dividend_cash),
            curve=[
                DcaCurvePoint(date=day.isoformat(), invested=str(inv), value=str(val))
                for day, inv, val in thin_curve(result.curve)
            ],
            warnings=list(result.warnings),
        )

    def run(self, session: Session, code: str, query: DcaBacktestQuery) -> DcaBacktestData:
        """执行多方案回测。"""
        warnings: List[str] = []
        nav, nav_warnings = self._load_nav(session, code, query)
        warnings.extend(nav_warnings)
        fund = FundRepository(session).get(code)
        fund_info = {
            "code": code,
            "name": fund.name if fund else code,
            "category": fund.category if fund else "",
        }

        plans = []
        for p in query.plans:
            domain = self._to_domain(p)
            if not domain.label:
                domain = replace(domain, label=_auto_label(domain))
            plans.append(domain)

        # 指数按方案去重加载；MA_INDEX 用对应指数，MA_NAV 不需要指数。
        index_points: List[IndexPoint] = []
        index_codes = sorted({p.index_code for p in plans if p.strategy == "MA_INDEX"})
        if index_codes:
            index_points, index_warnings = self._load_index(session, index_codes[0], query.end)
            warnings.extend(index_warnings)
            if len(index_codes) > 1:
                warnings.append("一次回测只支持一个参考指数，已统一采用 " + index_codes[0])
            if not index_points:
                warnings.append("参考指数为空，MA_INDEX 方案已按定额执行")

        results = [run_plan(p, nav, index_points, query.start, query.end) for p in plans]
        for r in results:
            warnings.extend(r.warnings)
        dto_plans = [self._to_dto(r) for r in results]

        robust_dto: Dict[str, DcaRobustResult] = {}
        if query.robust:
            raw = robustness(plans, nav, index_points, query.start, query.end)
            for key, item in raw.items():
                robust_dto[key] = DcaRobustResult(
                    windows=item["windows"],
                    avgReturnRate=str(item["avgReturnRate"]),
                    bestRate=str(item["bestRate"]),
                    worstRate=str(item["worstRate"]),
                    winRateVsFixed=_s(item["winRateVsFixed"]),
                )

        best = max(dto_plans, key=lambda p: Decimal(p.returnRate)) if dto_plans else None
        if best and robust_dto.get(best.id):
            rb = robust_dto[best.id]
            robust_note = (
                f"多起点检验（{rb.windows} 个起点）中，该方案平均收益率 {rb.avgReturnRate}%，"
                f"最好 {rb.bestRate}% / 最差 {rb.worstRate}%"
            )
            if rb.winRateVsFixed is not None:
                robust_note += f"，跑赢定额方案的起点占 {rb.winRateVsFixed}%"
            robust_note += "。"
        else:
            robust_note = ""

        # 机会成本基准：拿第一个有扣款流的方案，按同样节奏放进固定年化现金账户。
        base_flows: List[Tuple[date, Decimal]] = []
        for r in results:
            if r.contribution_flows:
                base_flows = r.contribution_flows
                break
        cash_rate = Decimal("0.015")
        raw_bench = cash_benchmark(base_flows, query.end, cash_rate) if base_flows else None
        benchmark = (
            CashBenchmark(
                annualRate=str(cash_rate),
                invested=str(raw_bench["invested"]),
                finalValue=str(raw_bench["finalValue"]),
                profit=str(raw_bench["profit"]),
                returnRate=str(raw_bench["returnRate"]),
            )
            if raw_bench else None
        )

        # 描述性状态量：价格位置不能当估值用，尤其对波动上行的趋势型资产。
        raw_state = asset_state(nav, query.end)
        above = raw_state.get("aboveMa250")
        ret3 = raw_state.get("return3y")
        trend_like = bool(above is not None and above > 0 and ret3 is not None and ret3 > 0)
        if trend_like:
            hint = (
                "这只基金长期站在 250 日均线之上且近三年为正，属于趋势型："
                "净值历史位置会长期偏高，不能据此判断贵贱。更该看股息率与国债收益率之差"
                "（股债利差），但本工具暂未接入授权利率/股息数据源，故不提供该指标，也不猜测。"
            )
        else:
            hint = "净值位置只是相对自身历史的描述，不是估值判断，也不预测涨跌。"
        state = AssetState(
            latestNav=_s(raw_state.get("latestNav")),
            currentDrawdown=_s(raw_state.get("currentDrawdown")),
            aboveMa250=_s(above),
            return1y=_s(raw_state.get("return1y")),
            return3y=_s(ret3),
            volatility1y=_s(raw_state.get("volatility1y")),
            trendLike=trend_like,
            hint=hint,
        )
        warnings.append("股债利差所需的指数股息率与 10 年期国债收益率暂无可用授权数据源，未提供该指标")

        segments: List[str] = [
            f"本区间内收益率最高的是「{best.label}」（{best.returnRate}%）" if best else "无有效方案"
        ]
        if robust_note:
            segments.append(robust_note.rstrip("。"))
        if benchmark:
            segments.append(
                f"同期按 {cash_rate * 100}% 年化假设持有现金的期末收益率为 {benchmark.returnRate}%（假设值）"
            )
        lump = [p for p in dto_plans if p.frequency == "LUMP_SUM"]
        if lump and (best is None or best.id != lump[0].id):
            segments.append(
                f"同样总资金期初一次性买入为 {lump[0].returnRate}%，"
                "可看出分期定投在趋势上行资产上的机会成本"
            )
        cash_plans = [p for p in dto_plans if "现金分红" in p.label]
        if cash_plans:
            segments.append("现金分红方案把分红以现金取出，与红利再投资方案的差额即分红再投资的长期贡献")
        segments.append(
            "智能策略每期金额浮动、总投入与定额方案不同，跨方案请优先比较年化 XIRR 与多起点结果，"
            "不要只看绝对收益"
        )
        segments.append(
            "频率差异本质上是买入时点的采样差异，长期看通常很小；"
            "智能策略在单边上涨市往往因减仓而落后，在震荡/下跌市才可能占优"
        )
        if trend_like:
            segments.append("该品种呈趋势上行特征，净值位置分位易长期偏高，不宜当作估值信号")
        segments.append("以上均为历史回测，换区间结论常反转，不构成投资建议")
        note = "。".join(segments) + "。"

        warnings = list(dict.fromkeys(warnings))
        meta = DcaMeta(
            start=query.start.isoformat(),
            end=query.end.isoformat(),
            tradeDays=len(nav),
            navSource="tiantianfund:pingzhongdata",
            indexSource="eastmoney:index-kline" if index_points else "UNAVAILABLE",
            indexCodes=index_codes,
            cashRate=str(cash_rate),
            warnings=warnings,
        )
        return DcaBacktestData(
            fund=fund_info,
            meta=meta,
            plans=dto_plans,
            robust=robust_dto,
            benchmark=benchmark,
            assetState=state,
            comparison=DcaComparison(bestPlanId=best.id if best else None, note=note),
        )
