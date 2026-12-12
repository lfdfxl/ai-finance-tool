"""板块数据接口控制器。

用途: 暴露「大盘 → 板块」只读接口，负责参数校验、服务调用与统一响应包装。
模块: controller.sector
作者: WorkBuddy
创建/更新时间: 2026-11-29
依赖: fastapi, app.deps, app.service.sector_service
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.datasource.sector import SectorDataSourceError
from app.deps import Container, get_container, get_request_id, get_session, require_module
from app.errors import DataSourceUnavailableError, InvalidParamError
from app.service.sector_service import (
    MARKET_CODES,
    SECTOR_DEFAULT_DAYS,
    SECTOR_MAX_DAYS,
    SECTOR_MIN_DAYS,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["market"])

#: 行业代码固定为 6 位数字（同花顺行业 881xxx / 881xxx 系列）
_SECTOR_CODE = re.compile(r"^\d{6}$")
#: 叠加个股只接受 6 位 A 股代码
_A_SHARE_CODE = re.compile(r"^\d{6}$")


@router.get(
    "/market/sectors",
    summary="板块列表（同花顺行业）",
    description=(
        "返回同花顺行业分类下的全部板块（约 90 个），按同花顺页面顺序排列。\n\n"
        "- `close` / `changePct` 来自板块指数日线（本地缓存，按年增量补齐）；\n"
        "- `valuationAvailable` 表示该板块的成分口径是否已能对齐（能对齐才提供估值）；\n"
        "- 板块指数首次访问时才回源，列表本身不会为未知板块拉取历史。"
    ),
)
def sector_catalog(
    request_id: str = Depends(get_request_id),
    session: Session = Depends(get_session),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """返回板块列表。

    Args:
        request_id: 请求链路 id。
        session: 数据库会话（本地缓存）。
        container: 依赖容器。

    Raises:
        DataSourceUnavailableError: 上游不可用且本地无缓存（503）。
    """
    try:
        data = container.sector_service.catalog(session)
    except SectorDataSourceError as exc:
        logger.warning("板块列表不可用 err=%s", exc)
        raise DataSourceUnavailableError(
            "板块列表暂时不可用，请稍后重试", detail=str(exc)[:200]
        ) from exc

    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}


@router.get(
    "/market/sectors/{code}",
    summary="板块详情（指数 + 平均/加权 PE、PB + 估值带）",
    description=(
        "返回单个板块的指数走势、平均 PE/PB、加权平均 PE/PB，以及五条序列各自的"
        "高估线（P80）/中位线（高低轨中点）/低估线（P20）。\n\n"
        "- 板块指数取同花顺行业指数；估值由成分口径的个股估值聚合而来；\n"
        "- 平均为截面算术平均（只取正值），加权为整体法 `Σ市值 / Σ(市值/PE)`；\n"
        "- `overlay` 用于同框对比：传入 `overlay` 个股代码时，同时返回该股的"
        "价格/PE/PB 与对照大盘指数，前端按首日归一化后共用一个比例尺；\n"
        "- 估值底座尚未回填时不会阻塞请求，只在 `meta.warnings` 里说明并后台补齐。"
    ),
)
def sector_detail(
    code: str,
    days: int = Query(
        SECTOR_DEFAULT_DAYS,
        ge=SECTOR_MIN_DAYS,
        le=SECTOR_MAX_DAYS,
        description="交易日根数",
    ),
    overlay: Optional[str] = Query(
        None, description="叠加的 A 股代码（6 位数字），不传则不叠加"
    ),
    market: str = Query("SH000001", description="对照大盘指数代码"),
    request_id: str = Depends(get_request_id),
    session: Session = Depends(get_session),
    access: None = Depends(require_module("market", "market")),
    container: Container = Depends(get_container),
) -> Dict[str, Any]:
    """返回板块详情。

    Args:
        code: 行业代码（881xxx）。
        days: 交易日根数（60–1250）。
        overlay: 叠加的个股代码。
        market: 对照大盘指数代码。
        request_id: 请求链路 id。
        session: 数据库会话（本地缓存）。
        container: 依赖容器。

    Raises:
        InvalidParamError: 代码格式不对。
        DataSourceUnavailableError: 指数日线既取不到也没有缓存（503）。
    """
    if not _SECTOR_CODE.match(code):
        raise InvalidParamError("行业代码需要 6 位数字，如 881121")
    if overlay is not None:
        overlay = overlay.strip()
    if overlay and not _A_SHARE_CODE.match(overlay):
        raise InvalidParamError("叠加个股需要 6 位 A 股代码")
    # 对照大盘必须走白名单：这个值会被拼进上游 URL 并落 daily_ohlcv，
    # 不校验时小写代码会静默变成另一只标的，非法字符还能穿透路径
    market = (market or "").strip().upper()
    if market not in MARKET_CODES:
        raise InvalidParamError(
            "不支持的对照指数代码：" + market[:16] + "；可选：" + "、".join(sorted(MARKET_CODES))
        )

    try:
        data = container.sector_service.detail(
            session,
            code,
            days=days,
            overlay_code=overlay or None,
            market_code=market,
        )
    except SectorDataSourceError as exc:
        logger.warning("板块详情不可用 code=%s err=%s", code, exc)
        raise DataSourceUnavailableError(
            "板块数据暂时不可用，请稍后重试", detail=str(exc)[:200]
        ) from exc

    return {"code": "OK", "message": "success", "data": data.model_dump(), "requestId": request_id}
