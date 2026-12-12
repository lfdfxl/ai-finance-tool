"""搜索历史与系统状态接口控制器。

用途: 暴露匿名搜索历史的读写接口，以及健康检查与元信息接口。
模块: controller.history
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: fastapi, app.deps
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.deps import Container, get_container, get_request_id, get_session
from app.domain.enums import DISCLAIMER, Adjust, BandMethod, Metric
from app.dto.stock import SearchHistoryCreate, SearchHistoryQuery
from app.errors import InvalidParamError
from app.util.validator import clean_validation_message

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["search-history"])


@router.get(
    "/search-history",
    summary="读取搜索历史",
    description=(
        "按匿名 clientId 返回最近搜索记录（按时间倒序）。\n\n"
        "- 服务端按 (clientId, market, code) 去重，仅保留最近 20 条；\n"
        "- 不记录 IP / UA / 账号等任何可识别信息。"
    ),
)
def get_search_history(
    clientId: str = Query(..., min_length=8, max_length=64, description="前端生成的匿名 ID"),
    limit: int = Query(5, ge=1, le=50, description="返回条数，默认 5"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """读取某 clientId 的搜索历史。

    Args:
        clientId: 匿名客户端 ID。
        limit: 返回条数。
        session: ORM 会话。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为 ``{items, total, limit}``。

    Raises:
        InvalidParamError: 参数不合法。

    Example:
        GET /api/v1/search-history?clientId=3f0a...&limit=5
    """
    try:
        query = SearchHistoryQuery(clientId=clientId, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise InvalidParamError(
            f"参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    items, total = container.history_service.list_recent(session, query)
    return _ok(
        {
            "items": [i.model_dump(mode="json") for i in items],
            "total": total,
            "limit": container.settings.search_history_limit,
        },
        request_id,
    )


@router.post(
    "/search-history",
    summary="写入搜索历史",
    description=(
        "记录一次搜索。同一 (clientId, market, code) 幂等：已存在则刷新时间，"
        "不产生重复行；超过保留上限自动裁剪最旧记录。"
    ),
    status_code=200,
)
def post_search_history(
    payload: SearchHistoryCreate,
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """写入一条搜索历史。

    Args:
        payload: 请求体（已由 pydantic 校验）。
        session: ORM 会话。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为写入后的条目。

    Example:
        POST /api/v1/search-history
        {"clientId": "3f0a...", "market": "A_SHARE", "code": "600000", "name": "浦发银行"}
    """
    item = container.history_service.record(session, payload)
    return _ok(item.model_dump(mode="json"), request_id)


@router.delete(
    "/search-history",
    summary="删除一条搜索历史",
    description=(
        "按 (clientId, market, code) 精确删除一条记录，只影响该匿名身份下的这一条。\n\n"
        "- 删除幂等：记录不存在时返回 `deleted=0`，不报错；\n"
        "- 不提供「清空全部」，避免误操作把用户历史一次清掉。"
    ),
)
def delete_search_history(
    clientId: str = Query(..., min_length=8, max_length=64, description="前端生成的匿名 ID"),
    market: str = Query(..., min_length=1, max_length=16, description="市场，如 A_SHARE"),
    code: str = Query(..., min_length=1, max_length=16, description="证券代码"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """删除一条搜索历史。

    Args:
        clientId: 匿名客户端 ID。
        market: 市场。
        code: 证券代码。
        session: ORM 会话。
        container: 依赖容器。
        request_id: 请求追踪 ID。

    Returns:
        统一响应信封，``data`` 为 ``{deleted}``。

    Example:
        DELETE /api/v1/search-history?clientId=3f0a...&market=A_SHARE&code=600000
    """
    deleted = container.history_service.remove(session, clientId, market, code)
    # 只记前 8 位：clientId 是匿名标识，完整写入会让人把日志里的搜索行为串成一个人的画像
    logger.info(
        "搜索历史删除 client=%s… market=%s code=%s deleted=%s",
        clientId[:8], market, code, deleted,
    )
    return _ok({"deleted": deleted}, request_id)


@router.get(
    "/meta",
    summary="枚举与口径元信息",
    description="返回前端渲染下拉框/按钮所需的枚举值与全局免责声明，避免前端硬编码。",
)
def get_meta(request_id: str = Depends(get_request_id)) -> Dict[str, Any]:
    """返回枚举与口径元信息。

    Returns:
        统一响应信封，``data`` 含市场、复权、指标、算法与免责声明。
    """
    return _ok(
        {
            "markets": [{"value": "ALL", "label": "全部"}, {"value": "A_SHARE", "label": "A股"}, {"value": "HK", "label": "港股"}],
            "adjusts": [
                {"value": Adjust.QFQ.value, "label": "前复权"},
                {"value": Adjust.NONE.value, "label": "不复权（除权价）"},
                {"value": Adjust.HFQ.value, "label": "后复权"},
            ],
            "metrics": [
                {"value": Metric.PRICE.value, "label": "股价"},
                {"value": Metric.PE.value, "label": "PE"},
                {"value": Metric.PB.value, "label": "PB"},
            ],
            "bandMethods": [
                {"value": BandMethod.QUANTILE.value, "label": "分位数法"},
                {"value": BandMethod.NORMAL.value, "label": "均值±1.5σ（对照）"},
            ],
            "quickRanges": [1, 2, 3, 4, 5, 7, 10],
            "defaults": {
                "adjust": Adjust.QFQ.value,
                "activeMetric": Metric.PE.value,
                "highPercentile": "0.8",
                "lowPercentile": "0.2",
                "peDefinition": "TTM",
                "pbDefinition": "MRQ",
                "searchHistoryLimit": 20,
                "searchHistoryDisplay": 5,
            },
            "disclaimer": DISCLAIMER,
        },
        request_id,
    )


@router.get(
    "/health",
    summary="健康检查",
    description="返回服务与数据库可用性，用于容器探针与部署校验。",
    tags=["system"],
)
def health(
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """健康检查。

    Returns:
        统一响应信封，``data`` 含 db 状态与已装载数据源。
    """
    return _ok(
        {
            "status": "ok",
            "database": "up" if container.db.healthcheck() else "down",
            "providers": [
                {"name": p.name, "available": _safe_available(p)}
                for p in container.registry.providers()
            ],
        },
        request_id,
    )


def _safe_available(provider: Any) -> bool:
    """安全探测 provider 可用性。"""
    try:
        return bool(provider.available())
    except Exception:  # noqa: BLE001
        return False


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    """构造统一成功响应。"""
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}
