"""财报数据服务：取数（带缓存）→ 按行业选模板 → 组装响应。"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from app.datasource.finance import (
    FinanceDataProvider,
    FinanceRawRow,
    build_secucode,
    parse_row,
)
from app.domain.finance import TEMPLATES, build_finance_view, resolve_template
from app.dto.finance import (
    MAX_FINANCE_PERIODS,
    FinanceChart,
    FinanceMeta,
    FinanceMetricRow,
    FinancePeriod,
    FinanceQuery,
    FinanceSeries,
    FinanceViewData,
)
from app.datasource.base import ProviderUnavailableError
from app.errors import DataSourceUnavailableError, InvalidParamError, NoDataError
from app.repository.finance_repo import FinanceCacheRepository
from app.repository.stock_repo import StockRepository

logger = logging.getLogger(__name__)

#: 缓存有效期（小时）。财报按季度披露，24 小时足够，避免频繁回源。
CACHE_TTL_HOURS = 24
_CODE_RE = re.compile(r"^\d{6}$")


def _row_from_cache(item: dict) -> FinanceRawRow:
    """把缓存里的一条记录还原成 ``FinanceRawRow``（结构自包含）。"""
    report_date = item.get("reportDate")
    if not report_date:
        raise ValueError("缓存记录缺少 reportDate")
    notice = item.get("noticeDate")
    return FinanceRawRow(
        report_date=datetime.strptime(report_date, "%Y-%m-%d"),
        report_name=str(item.get("reportName") or ""),
        notice_date=datetime.strptime(notice, "%Y-%m-%d") if notice else None,
        currency=str(item.get("currency") or "CNY"),
        org_type=str(item.get("orgType") or "通用"),
        values=item.get("values") or {},
    )


class FinanceService:
    """财报数据服务。

    Args:
        provider: 财务指标数据源。
    """

    def __init__(self, provider: FinanceDataProvider) -> None:
        self.provider = provider

    def _load_rows(
        self, session: Session, code: str, secucode: str, periods: int, force: bool
    ) -> tuple[List[FinanceRawRow], bool, List[str], datetime]:
        """取原始记录，本地 SQLite 命中则不回源。

        回源时**一次取满 32 期**（页面最大档位），之后切换任意档位只读本地库切片。
        这样一只股票 24 小时内最多访问上游一次，而不是每换一个期数就请求一次。
        上游失败时若本地已有数据（哪怕已过期），回退到本地缓存并在页面提示，
        既不中断查询，也避免反复重试把 IP 打进黑名单。

        Returns:
            ``(原始记录, 是否来自本地缓存, 告警, 数据取数时间)``。
        """
        warnings: List[str] = []
        repo = FinanceCacheRepository(session)
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        cached_rows: List[FinanceRawRow] = []
        cached_at: Optional[datetime] = None
        # force 只跳过「新鲜缓存命中」，仍读出缓存用于上游失败时兜底
        cached = repo.get(code)
        if cached is not None:
            cached_at = cached.updated_at
            try:
                payload = json.loads(cached.payload)
                cached_rows = [_row_from_cache(r) for r in payload.get("rows", [])]
            except (ValueError, KeyError, TypeError) as exc:
                warnings.append(f"本地缓存解析失败，已回源：{exc}")
                cached_rows = []

        if cached_rows and not force:
            age = now - (cached_at or now)
            if age < timedelta(hours=CACHE_TTL_HOURS) and len(cached_rows) >= periods:
                logger.info("FINANCE cache-hit code=%s periods=%s cached=%s", code, periods, cached_at)
                return cached_rows[:periods], True, warnings, cached_at
            if age >= timedelta(hours=CACHE_TTL_HOURS):
                warnings.append("本地缓存已超过 24 小时，本次回源更新")
            else:
                warnings.append(
                    f"本地缓存仅 {len(cached_rows)} 期，不足以覆盖请求的 {periods} 期，已回源补齐"
                )

        logger.info(
            "FINANCE upstream-fetch code=%s secucode=%s periods=%s force=%s",
            code, secucode, MAX_FINANCE_PERIODS, force,
        )
        try:
            rows = self.provider.fetch_main_indicators(secucode, MAX_FINANCE_PERIODS)
        except ProviderUnavailableError as exc:
            if cached_rows:
                warnings.append(
                    "上游暂不可用，已回退到本地缓存（取数时间 "
                    + (cached_at.isoformat(timespec="seconds") if cached_at else "未知")
                    + "）；" + str(exc)
                )
                return cached_rows[:periods], True, warnings, cached_at or now
            raise DataSourceUnavailableError(
                "财务数据源暂不可用，请稍后重试", detail=str(exc)
            ) from exc
        if not rows:
            if cached_rows:
                warnings.append("上游本次无数据，已回退到本地缓存")
                return cached_rows[:periods], True, warnings, cached_at or now
            raise NoDataError(
                "该股票暂无可用的财务指标（可能上市时间过短或数据源未收录）",
                detail=f"secucode={secucode}",
            )

        fetched_at = now
        try:
            repo.save(
                code,
                json.dumps(
                    {
                        "periods": len(rows),
                        "orgType": rows[0].org_type,
                        # 缓存自包含：把 report_date / notice_date 一并写入，
                        # 不再假设上游 values 里一定有 REPORT_DATE
                        "rows": [
                            {
                                "reportDate": r.report_date.date().isoformat(),
                                "reportName": r.report_name,
                                "noticeDate": (
                                    r.notice_date.date().isoformat() if r.notice_date else None
                                ),
                                "currency": r.currency,
                                "orgType": r.org_type,
                                "values": r.values,
                            }
                            for r in rows
                        ],
                    },
                    ensure_ascii=False,
                ),
            )
            # 显式提交：FastAPI 的 yield 依赖清理发生在响应发送之后，
            # 不提前提交的话「刚取完数立刻再请求」会读不到缓存（实测会）。
            session.commit()
        except (ValueError, TypeError) as exc:  # 缓存写失败不影响主流程
            logger.warning("财报缓存写入失败 code=%s err=%s", code, exc)
        return rows[:periods], False, warnings, fetched_at

    def get(self, session: Session, code: str, query: FinanceQuery) -> FinanceViewData:
        """取一只股票的财报视图。

        Args:
            session: 数据库会话。
            code: 证券代码（A 股 6 位）。
            query: 查询参数。

        Returns:
            ``FinanceViewData``。

        Raises:
            InvalidParamError: 代码格式或市场不支持。
            NoDataError: 数据源无该股票财务数据。
            ProviderUnavailableError: 数据源不可用。
        """
        market = (query.market or "").upper()
        # 先判市场再判代码：港股价码是 5 位，若先校验 6 位会给出误导性的报错
        if market == "HK":
            raise InvalidParamError(
                "财报数据目前只覆盖 A 股（沪/深/北），港股暂不支持",
                detail=f"market={market} code={code}",
            )
        if not _CODE_RE.match(code or ""):
            raise InvalidParamError("股票代码必须是 6 位数字", detail=f"code={code!r}")
        secucode = build_secucode(market, code)
        if secucode is None:
            raise InvalidParamError(
                "无法识别该代码所属市场，财报数据只覆盖 A 股（沪/深/北）",
                detail=f"market={market} code={code}",
            )

        rows, from_cache, warnings, fetched_at = self._load_rows(
            session, code, secucode, query.periods, query.force
        )
        org_type = rows[0].org_type
        template_key = resolve_template(org_type)
        view = build_finance_view(rows, template_key)
        template = TEMPLATES[template_key]

        # 名称优先取本地股票表；未搜索过的股票还没入库，退化为上游返回的简称，
        # 而不是把 6 位代码当名字显示
        stock = StockRepository(session).get_by_market_code(market, code)
        upstream_name = str(rows[0].values.get("SECURITY_NAME_ABBR") or "").strip()
        name = stock.name if stock else (upstream_name or code)

        latest = rows[0]
        meta = FinanceMeta(
            code=code,
            name=name,
            market=market,
            secucode=secucode,
            orgType=org_type,
            template=template_key,
            templateLabel=template["label"],
            focus=template["focus"],
            periods=len(rows),
            latestReport=latest.report_name,
            latestNoticeDate=(
                latest.notice_date.date().isoformat() if latest.notice_date else None
            ),
            # 显示的是「数据取数时间」，缓存命中时不能显示成当前请求时间，
            # 否则用户会误以为刚回源过。
            updatedAt=fetched_at.replace(tzinfo=timezone.utc).isoformat(timespec="seconds"),
            fromCache=from_cache,
            warnings=warnings,
        )

        return FinanceViewData(
            meta=meta,
            periods=[FinancePeriod(**p) for p in view["periods"]],
            charts=[
                FinanceChart(
                    key=c["key"], title=c["title"], kind=c["kind"], note=c["note"],
                    bars=[FinanceSeries(**s) for s in c["bars"]],
                    lines=[FinanceSeries(**s) for s in c["lines"]],
                )
                for c in view["charts"]
            ],
            metrics=[FinanceMetricRow(**m) for m in view["metrics"]],
        )
