"""大盘数据接口控制器。

用途: 暴露「大盘数据」只读接口，负责参数校验、服务调用与统一响应包装。
模块: controller.market
作者: WorkBuddy
创建/更新时间: 2026-11-27
依赖: fastapi, app.deps, app.service.market_service
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, Query

from app.datasource.market import DEFAULT_CODE, INDEXES, MarketDataSourceError
from app.deps import Container, get_container, get_request_id
from app.errors import DataSourceUnavailableError, InvalidParamError
from app.service.market_service import MAX_DAYS, MIN_DAYS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["market"])

#: 前端下拉框用：代码 + 名称（顺序与数据源声明一致）
INDEX_OPTIONS = [{"code": code, "name": meta["name"]} for code, meta in INDEXES.items()]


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
