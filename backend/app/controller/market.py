"""大盘数据接口控制器。

用途: 暴露「大盘数据」只读接口，负责参数校验、服务调用与统一响应包装。
模块: controller.market
作者: WorkBuddy
创建/更新时间: 2026-11-27
依赖: fastapi, app.deps, app.service.market_service
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.datasource.index_valuation import INDEXES as POSITION_INDEXES
from app.datasource.market import DEFAULT_CODE, INDEXES, KLINE_PERIODS, MarketDataSourceError
from app.deps import Container, get_container, get_request_id, get_session, require_module
from app.errors import DataSourceUnavailableError, InvalidParamError
from app.service.market_service import (
    MAX_DAYS,
    MIN_DAYS,
    TURNOVER_MAX_YEARS,
    TURNOVER_MIN_YEARS,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["market"])

#: 前端下拉框用：代码 + 名称（顺序与数据源声明一致）
INDEX_OPTIONS = [{"code": code, "name": meta["name"]} for code, meta in INDEXES.items()]

#: 叠加个股只接受 6 位 A 股代码（港股/美股暂无同口径的量能数据）
_A_SHARE_CODE = re.compile(r"^\d{6}$")
_DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_kline_date(value: Optional[str], label: str) -> Optional[str]:
    """校验自选日期区间参数，空串按未传处理。"""
    if not value:
        return None
    if not _DATE_TEXT.match(value):
        raise InvalidParamError(f"{label} 须为 YYYY-MM-DD 格式")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidParamError(f"{label} 不是有效日期：" + value[:16]) from exc
    return value


@router.get(
    "/market/overview",
    summary="大盘数据总览",
    description=(
        "返回主要指数的当日快照、选中指数的当日分时与近 N 日日线。\n\n"
        "- 数值类展示字段为已格式化字符串，图表序列为数值；\n"
        "- 当日分时来自指数行情接口，一个交易日约 241 个点；\n"
        "- 上游不可用时返回 503 `DATA_SOURCE_UNAVAILABLE`，不会用示例数据顶替。"
    ),
)
def market_overview(
    code: str = Query(DEFAULT_CODE, description="指数代码，如 SH000001；未知代码按默认处理"),
    days: int = Query(60, ge=MIN_DAYS, le=MAX_DAYS, description="日线根数"),
    request_id: str = Depends(get_request_id),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """组装并返回大盘概览。

    Args:
        code: 指数代码。
        days: 日线根数。
        request_id: 请求链路 id。
        container: 依赖容器。

    Raises:
        InvalidParamError: 代码不在支持列表内。
        DataSourceUnavailableError: 上游不可用（503）。
    """
    if code not in INDEXES:
        raise InvalidParamError(
            "不支持的指数代码：" + code[:16] + "；可选：" + "、".join(INDEXES)
        )

    try:
        data = container.market_service.overview(code, days)
    except MarketDataSourceError as exc:
        logger.warning("大盘数据不可用 code=%s err=%s", code, exc)
        raise DataSourceUnavailableError(
            "大盘行情暂时不可用，请稍后重试", detail=str(exc)[:200]
        ) from exc

    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}


@router.get(
    "/market/kline",
    summary="指数历史 K 线（日 / 周 / 月）",
    description=(
        "返回选中指数的日/周/月 K 线，含开高低收与成交量。\n\n"
        "- `period` 可选 `day` / `week` / `month`；周、月线按自然周/自然月聚合或取上游原生周期；\n"
        "- 自定义时间段：传 `start` / `end`（`YYYY-MM-DD`，可只传一端），三周期通用，"
        "与 `limit` 模式互斥（优先按日期区间取数）；不传则按 `limit` 取最近 N 根；\n"
        "- 数据源按轮询分摊，单源报错自动切换至东财 / 腾讯 / 新浪其余厂商，并进入冷却；\n"
        "- 全部上游不可用时若存在近期缓存则展示缓存并在 `meta.warnings` 明示，无缓存时返回 503。"
    ),
)
def market_kline(
    code: str = Query(DEFAULT_CODE, description="指数代码，如 SH000001"),
    period: str = Query("day", description="K 线周期：day / week / month"),
    limit: int = Query(60, ge=20, le=1000, description="K 线根数（未传 start/end 时生效）"),
    start: Optional[str] = Query(None, description="起始日期 YYYY-MM-DD（含）"),
    end: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD（含）"),
    request_id: str = Depends(get_request_id),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """返回指数历史 K 线。"""
    if code not in INDEXES:
        raise InvalidParamError(
            "不支持的指数代码：" + code[:16] + "；可选：" + "、".join(INDEXES)
        )
    if period not in KLINE_PERIODS:
        raise InvalidParamError("不支持的 K 线周期：" + period[:16] + "；可选：day、week、month")
    start_day = _parse_kline_date(start, "start")
    end_day = _parse_kline_date(end, "end")
    if start_day and end_day and start_day > end_day:
        raise InvalidParamError("起始日期不能晚于结束日期")

    try:
        data = container.market_service.kline(code, period, limit, start=start_day, end=end_day)
    except MarketDataSourceError as exc:
        logger.warning("指数 K 线不可用 code=%s period=%s err=%s", code, period, exc)
        raise DataSourceUnavailableError(
            "指数历史数据暂时不可用，请稍后重试", detail=str(exc)[:200]
        ) from exc

    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}


@router.get(
    "/market/turnover",
    summary="沪深两市逐日成交量 / 成交额",
    description=(
        "返回沪深两市逐日成交量与成交额（可叠加一只个股的成交额），用于观察市场量能。\n\n"
        "- 沪市取上证指数、深市取深证综指（覆盖全市场，不是成分股）；\n"
        "- 逐日数据落库在 daily_ohlcv，按“缺哪年补哪年”增量更新，已覆盖时零回源；\n"
        "- `amount` 在任一市场缺数据时为 null（不拿半天数据冒充全天）；\n"
        "- 叠加上限一只 A 股（6 位代码），个股成交额走副轴。"
    ),
)
def market_turnover(
    years: int = Query(3, ge=TURNOVER_MIN_YEARS, le=TURNOVER_MAX_YEARS, description="回看年数"),
    overlay: Optional[str] = Query(
        None, description="叠加的 A 股代码（6 位数字），不传则不叠加"
    ),
    request_id: str = Depends(get_request_id),
    session: Session = Depends(get_session),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """返回量能序列。

    Args:
        years: 回看年数（1–5）。
        overlay: 叠加的个股代码。
        request_id: 请求链路 id。
        session: 数据库会话（本地缓存）。
        container: 依赖容器。

    Raises:
        InvalidParamError: 个股代码格式不对。
        DataSourceUnavailableError: 数据源不可用且本地无缓存（503）。
    """
    if overlay is not None:
        overlay = overlay.strip()
    if overlay and not _A_SHARE_CODE.match(overlay):
        raise InvalidParamError("叠加个股需要 6 位 A 股代码")

    try:
        data = container.market_service.turnover(session, years, overlay or None)
    except MarketDataSourceError as exc:
        logger.warning("量能数据不可用 years=%s overlay=%s err=%s", years, overlay, exc)
        raise DataSourceUnavailableError(
            "成交量 / 成交额暂时不可用，请稍后重试", detail=str(exc)[:200]
        ) from exc

    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}


@router.get(
    "/market/index-position",
    summary="指数位置（PE 分位 / 估值带 / 股债利差）",
    description=(
        "返回单个宽基指数的估值位置：滚动 PE 历史序列、全历史与近 10/5/3 年分位、"
        "P80/P20 估值带，以及当前 PB、股息率与股债利差。\n\n"
        f"- 支持的指数：{'、'.join(f'{code} {name}' for code, name in POSITION_INDEXES.items())}；\n"
        "- PE 取中证官网滚动市盈率历史（2011-06-28 起），快照里的静态市盈率不参与计算；\n"
        "- PB 与股息率只有当日快照，**没有历史分位**，其历史自启用之日起逐日累积；\n"
        "- 股债利差 = 指数股息率 − 10 年期国债收益率；\n"
        "- 自选区间：传 `start` / `end`（`YYYY-MM-DD`，可只传一端），分位以区间末交易日为锚点，"
        "并额外给出「自选区间」窗口，图表只画区间内的点；\n"
        "- 上游不可用时优先展示本地已有序列，并在 `meta.warnings` 明示。"
    ),
)
def market_index_position(
    code: str = Query("000300", description="指数代码，如 000300 沪深300 / 000906 中证800"),
    start: Optional[str] = Query(None, description="自选区间起始日期 YYYY-MM-DD（含）"),
    end: Optional[str] = Query(None, description="自选区间结束日期 YYYY-MM-DD（含）"),
    request_id: str = Depends(get_request_id),
    session: Session = Depends(get_session),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """返回指数位置分析结果。

    Args:
        code: 指数代码。
        start: 自选区间起点。
        end: 自选区间终点。
        request_id: 请求链路 id。
        session: 数据库会话（本地底座读写）。
        container: 依赖容器。

    Raises:
        InvalidParamError: 指数代码不支持、日期格式不对或区间内无数据。
        NoDataError: 本地无 PE 序列且上游也取不到。
    """
    start_day = _parse_kline_date(start, "start")
    end_day = _parse_kline_date(end, "end")
    data = container.index_position_service.position(session, code, start_day, end_day)
    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}
