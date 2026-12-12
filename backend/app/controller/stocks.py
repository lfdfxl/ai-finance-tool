"""股票相关接口控制器。

用途: 暴露搜索、同业对比与估值图表三个只读接口，负责参数绑定、服务调用与响应包装。
模块: controller.stocks
作者: WorkBuddy
创建/更新/update: 2026-10-27
依赖: fastapi, app.deps, app.service.*
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.orm import Session

from app.deps import Container, get_container, get_request_id, get_session, require_module
from app.domain.enums import Adjust, BandMethod, Market, Metric
from app.dto.chart import ValuationChartQuery
from app.dto.dividend import DividendQuery
from app.dto.finance import (
    FINANCE_PERIOD_OPTIONS,
    MAX_FINANCE_PERIODS,
    FinanceQuery,
)
from app.dto.peer import MAX_PEERS, MIN_PEERS, PeerCompareQuery
from app.dto.stock import MarketFilter, SearchHistoryCreate, StockSearchQuery
from app.errors import InvalidParamError
from app.util.validator import clean_validation_message, validate_code

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["stocks"])


@router.get(
    "/stocks/search",
    summary="股票模糊搜索",
    description=(
        "支持 A 股 / 港股，按代码、名称、拼音首字母模糊匹配，返回候选列表。\n\n"
        "- A 股代码 6 位，港股代码 5 位；\n"
        "- `market=ALL` 时同时搜索两个市场；\n"
        "- 上游不可用时自动降级到本地已缓存标的。"
    ),
    response_description="候选股票列表，统一信封 {code,message,data,requestId}",
)
def search_stocks(
    request: Request,
    q: str = Query(..., min_length=1, max_length=20, description="搜索关键字：代码 / 名称 / 拼音首字母"),
    market: MarketFilter = Query("ALL", description="市场筛选：ALL / A_SHARE / HK"),
    limit: int = Query(10, ge=1, le=50, description="候选数量上限"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """模糊搜索股票。

    Args:
        request: 请求对象（供后续扩展使用）。
        q: 关键字。
        market: 市场筛选。
        limit: 返回条数上限。
        session: ORM 会话。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为 ``{items, total, warnings}``。

    Raises:
        InvalidParamError: 关键字或参数不合法。

    Example:
        GET /api/v1/stocks/search?q=ZSYH&market=ALL&limit=10
    """
    try:
        query = StockSearchQuery(q=q, market=market, limit=limit)
    except Exception as exc:  # noqa: BLE001 - pydantic 校验错误转业务错误
        raise InvalidParamError(
            f"搜索参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    items, warnings = container.search_service.search(session, query)
    if not items:
        warnings = warnings + ["未找到匹配的证券，请尝试更换关键字或放宽市场筛选"]

    return _ok(
        {"items": [i.model_dump() for i in items], "total": len(items), "warnings": warnings},
        request_id,
    )


@router.get(
    "/stocks/peer-compare",
    summary="多股同业对比",
    description=(
        f"一次对比 {MIN_PEERS}~{MAX_PEERS} 只 A 股，返回逐股指标、行业基准与同业排名。\n\n"
        "**对比维度**\n"
        "- 行情：最新价、涨跌幅、成交额、换手率、量比、一年区间位置；\n"
        "- 规模：总市值、流通市值；\n"
        "- 估值：PE(TTM)、PE(动态)、PB(MRQ)；\n"
        "- 盈利：ROE(加权)、毛利率、净利率；\n"
        "- 成长：营收同比、净利同比；\n"
        "- 财务结构：资产负债率；\n"
        "- 行业：所属行业（一/二级）、行业成分股数、行业**中位数/均值**、"
        "个股在行业内的名次与分位。\n\n"
        "**口径说明**\n"
        "- 行情与估值来自腾讯财经 `qt.gtimg.cn`，实测与东方财富 push2 "
        "在 PE(TTM)、PB、总市值、换手率、量比等字段上逐项一致；\n"
        "- 财务类指标来自东方财富 F10，是**最新报告期**口径（如「2026中报」），"
        "**不是 TTM**，响应中的 `reportPeriod` 会标明；\n"
        "- 行业基准由**成分股实时快照自行聚合**（中位数为主、均值并列），"
        "不采用上游给出的「行业平均」——后者用算术平均，遇亏损股会严重失真；\n"
        "- 亏损股（PE ≤ 0）不参与估值类的中位数与排名；B 股不计入 A 股同业基准；\n"
        "- 所有数值以**字符串**下发，金额单位为亿元，百分比为百分数。\n\n"
        "**排名方向**：`peTtm`/`peDynamic`/`pb` 越小越靠前（asc），"
        "市值/ROE/毛利率/净利率/营收增速/净利增速越大越靠前（desc），"
        "资产负债率只展示不排名。"
    ),
    response_description="对比表数据，含 metrics / stocks / industries / warnings",
)
def peer_compare(
    request: Request,
    codes: str = Query(
        ...,
        min_length=5,
        max_length=120,
        description="逗号分隔的 A 股代码，2~6 只，如 600519,000858,600809",
    ),
    access: None = Depends(require_module("peer-compare", "peer_compare")),
    container: Container = Depends(get_container),
    session: Session = Depends(get_session),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """多股同业对比。

    Args:
        request: 请求对象。
        codes: 逗号分隔的代码串。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为 ``PeerCompareData`` 的字典形式。

    Raises:
        InvalidParamError: 代码非法或数量不在 2..6。
        DataSourceUnavailableError: 行情源不可用。

    Example:
        GET /api/v1/stocks/peer-compare?codes=600519,000858,600809
    """
    try:
        query = PeerCompareQuery(codes=codes)
    except Exception as exc:  # noqa: BLE001 - pydantic 校验错误转业务错误
        raise InvalidParamError(
            f"对比参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    data = container.peer_service.compare(query, session)
    return _ok(data.model_dump(), request_id)


@router.get(
    "/stocks/{market}/{code}/valuation-chart",
    summary="估值图表数据",
    description=(
        "返回指定标的在给定区间内的股价 / PE(TTM) / PB(MRQ) 序列，"
        "以及三个指标各自的 P80 / 中位 / P20 估值带。\n\n"
        "**口径说明**\n"
        "- 复权：`adjust=QFQ|NONE|HFQ`，默认前复权；PE/PB 不随复权变化；\n"
        "- PE 口径 TTM（亏损股为负，不参与分位计算，但图中原样显示）；\n"
        "- PB 口径 MRQ；\n"
        "- 估值线默认分位数法：低估=P20、高估=P80，中位线取两者中点（三条线等距）；\n"
        "- 所有数值以**字符串**下发，前端用 decimal.js 处理，避免浮点误差；\n"
        "- 数据源不支持某字段时该点为 `null`，**不补零**。\n\n"
        "**缓存**：重复查询优先读服务端本地缓存；缓存命中情况见 `meta.fromCache`。"
    ),
    response_description="估值图表数据，含 points / bands / meta / disclaimer",
)
def get_valuation_chart(
    request: Request,
    market: Market = Path(..., description="市场：A_SHARE / HK"),
    code: str = Path(..., description="证券代码：A 股 6 位，港股 5 位"),
    start: str = Query(..., description="起始日期 YYYY-MM-DD，含当日"),
    end: str = Query(..., description="结束日期 YYYY-MM-DD，含当日"),
    adjust: Adjust = Query(Adjust.QFQ, description="复权方式：QFQ 前复权 / NONE 不复权（除权价）/ HFQ 后复权"),
    activeMetric: Metric = Query(Metric.PE, description="当前选中指标：PRICE / PE / PB"),
    bandMethod: BandMethod = Query(BandMethod.QUANTILE, description="估值带算法：QUANTILE（分位数，默认）/ NORMAL（均值±1.5σ，对照）"),
    highPercentile: float = Query(0.8, ge=0.5, le=1.0, description="高分位，默认 0.8（与板块、基金一致）"),
    lowPercentile: float = Query(0.2, ge=0.0, le=0.5, description="低分位，默认 0.2（与板块、基金一致）"),
    tzOffsetMinutes: int = Query(480, ge=-720, le=840, description="客户端时区相对 UTC 的偏移分钟数"),
    access: None = Depends(require_module("valuation-chart", "data_display")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """获取估值图表数据。

    Args:
        request: 请求对象。
        market: 市场（路径参数）。
        code: 证券代码（路径参数）。
        start: 起始日期。
        end: 结束日期。
        adjust: 复权方式。
        activeMetric: 当前选中指标。
        bandMethod: 估值带算法。
        highPercentile: 高分位。
        lowPercentile: 低分位。
        tzOffsetMinutes: 客户端时区偏移。
        session: ORM 会话。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为 ``ValuationChartData`` 的字典形式。

    Raises:
        InvalidParamError: 日期格式错误或区间不合法。
        StockNotFoundError: 标的无法解析。
        NoDataError: 区间内无数据。

    Example:
        GET /api/v1/stocks/A_SHARE/600000/valuation-chart
            ?start=2023-01-01&end=2026-09-15&adjust=QFQ&activeMetric=PE
    """
    clean_code = validate_code(market, code)
    try:
        query = ValuationChartQuery(
            start=start,
            end=end,
            adjust=adjust,
            activeMetric=activeMetric,
            bandMethod=bandMethod,
            # 用字符串传入，让 DTO 内部转 Decimal，避免 float 精度噪声
            highPercentile=str(highPercentile),
            lowPercentile=str(lowPercentile),
            tzOffsetMinutes=tzOffsetMinutes,
        )
    except Exception as exc:  # noqa: BLE001
        raise InvalidParamError(
            f"图表参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    data = container.chart_service.get_chart(session, market, clean_code, query)
    return _ok(data.model_dump(), request_id)


@router.get(
    "/stocks/{market}/{code}/finance",
    summary="财报数据",
    description=(
        "返回指定股票最近若干期的**主要财务指标**，并按行业（通用 / 银行 / 保险 / 证券）"
        "给出对应的图表分组与指标清单。\n\n"
        "**数据来源**：东方财富 F10 `RPT_F10_FINANCE_MAINFINADATA`（单表 165 个字段）。\n\n"
        "**口径**\n"
        "- 报告期为累计口径（如三季报是 1-9 月累计），同比为与上年同期比较；\n"
        "- 金额统一换算为**亿元**（保留 2 位小数），比率为百分数原值；\n"
        "- 缺失字段下发 `null`，前端渲染成「—」，**绝不以 0 代替**；\n"
        "- 每期都带 `reportDate` / `reportName` / `noticeDate`，便于核对。\n\n"
        "**行业差异**：银行展示不良率、拨备覆盖率、资本充足率、存贷结构；"
        "保险展示已赚保费、赔付支出、新业务价值、偿付能力；"
        "证券展示净资本、经纪/自营/承销/两融风险资本；其余公司看成长、盈利、偿债与现金流。\n\n"
        "**范围**：目前只覆盖 A 股（沪 / 深 / 北），港股暂不支持。\n\n"
        "**缓存**：结果落在本地 SQLite，默认 24 小时有效；回源时一次取满 32 期，\n"
        "切换 4/8/12/16/20/24/28/32 期只从本地库切片，不再访问上游；\n"
        "上游不可用时自动回退到本地缓存。`force=true` 可强制回源。"
    ),
    response_description="财报视图数据，含 meta / periods / charts / metrics / disclaimer",
)
def get_finance(
    request: Request,
    market: Market = Path(..., description="市场：A_SHARE / HK（HK 暂不支持财报）"),
    code: str = Path(..., description="证券代码：A 股 6 位"),
    periods: int = Query(
        12, ge=FINANCE_PERIOD_OPTIONS[0], le=MAX_FINANCE_PERIODS,
        description="取最近多少期；页面档位 4/8/12/16/20/24/28/32",
    ),
    force: bool = Query(False, description="忽略缓存强制回源"),
    access: None = Depends(require_module("finance", "finance")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """获取财报数据。"""
    query = FinanceQuery(market=market.value, periods=periods, force=force)
    data = container.finance_service.get(session, code, query)
    return _ok(data.model_dump(), request_id)


@router.get(
    "/stocks/{market}/{code}/dividend-yield",
    summary="股息率与股债利差",
    description=(
        "返回指定股票的**滚动 12 个月股息率**、同日期的**国债收益率**（2/5/10/30 年）与\n"
        "**SHIBOR**（隔夜/1周/1月/3月/6月/9月/1年），以及两者的**利差**序列。\n\n"
        "**股息率口径**：滚动 12 个月每股**税前**现金分红 ÷ 当日**不复权**收盘价 × 100；\n"
        "只统计已实施（已除息）的现金分红，送转股不计入。\n\n"
        "**利差**：股息率 − 所选期限国债收益率（默认 10 年），单位百分点。\n\n"
        "**期限说明**：数据源只提供中国 2/5/10/30 年期国债收益率，"
        "1 年、3 年、7 年期**不提供也不插值**。SHIBOR 是银行间市场利率，"
        "不是央行政策利率。\n\n"
        "数值以字符串下发，缺失为 `null`；利率按「当日或之前最近一次」对齐到交易日。"
    ),
    response_description="股息率 / 各期限利率 / 利差 / 快照 / 区间统计",
)
def get_dividend_yield(
    request: Request,
    market: Market = Path(..., description="市场：A_SHARE（HK 暂不支持）"),
    code: str = Path(..., description="证券代码：A 股 6 位"),
    years: int = Query(3, ge=1, le=10, description="回看年数 1~10"),
    tenor: str = Query("10Y", description="利差用的国债期限：2Y / 5Y / 10Y / 30Y"),
    access: None = Depends(require_module("dividend", "dividend")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """股息率与股债利差。"""
    try:
        query = DividendQuery(market=market.value, years=years, tenor=tenor)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001
        raise InvalidParamError(
            f"参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc
    data = container.dividend_service.run(session, market.value, code, query)
    return _ok(data.model_dump(), request_id)


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    """构造统一成功响应。"""
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}
