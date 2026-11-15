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
    ) -> tuple[List[FinanceRawRow], bool, List[str]]:
        """取原始记录，命中缓存则不回源。

        Returns:
            ``(原始记录, 是否来自缓存, 告警)``。
        """
        warnings: List[str] = []
        repo = FinanceCacheRepository(session)
        if not force:
            cached = repo.get(code)
            if cached is not None:
                age = datetime.now(timezone.utc).replace(tzinfo=None) - cached.updated_at
                if age < timedelta(hours=CACHE_TTL_HOURS):
                    try:
                        payload = json.loads(cached.payload)
                        rows = [_row_from_cache(r) for r in payload.get("rows", [])]
                        if len(rows) >= periods:
                            return rows[:periods], True, warnings
                        warnings.append(
                            f"缓存仅 {len(rows)} 期，不足以覆盖请求的 {periods} 期，已回源补齐"
                        )
                    except (ValueError, KeyError, TypeError) as exc:
                        warnings.append(f"缓存解析失败，已回源：{exc}")

        try:
            rows = self.provider.fetch_main_indicators(secucode, periods)
        except ProviderUnavailableError as exc:
            raise DataSourceUnavailableError(
                "财务数据源暂不可用，请稍后重试", detail=str(exc)
            ) from exc
        if not rows:
            raise NoDataError(
                "该股票暂无可用的财务指标（可能上市时间过短或数据源未收录）",
                detail=f"secucode={secucode}",
            )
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
        return rows, False, warnings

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

        rows, from_cache, warnings = self._load_rows(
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
            updatedAt=datetime.now(timezone.utc).isoformat(timespec="seconds"),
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
