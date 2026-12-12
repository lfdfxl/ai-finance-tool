"""基金模块 HTTP 接口。

用途: 基金搜索与净值走势两个只读接口。
模块: controller.funds
作者: WorkBuddy
创建/更新时间: 2026-11-08
依赖: fastapi, app.deps, app.dto.fund, app.service.fund_service

路由刻意放在 ``/funds`` 下，与 ``/stocks`` 完全分离：
基金代码虽同为 6 位数字，但与 A 股代码段会撞号，混入股票路由会污染
搜索、图表、同业对比的既有语义，也会让前端的 market 枚举无谓膨胀。
"""

from __future__ import annotations

import re
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy.orm import Session

from app.deps import get_container, get_request_id, get_session, Container, require_module
from app.dto.compare import FundCompareQuery
from app.dto.dca import DcaBacktestQuery
from app.dto.fund import FundNavChartQuery, FundSearchHistoryCreate, FundSearchQuery
from app.errors import InvalidParamError
from app.util.validator import clean_validation_message

router = APIRouter(prefix="/api/v1", tags=["funds"])

_FUND_CODE_RE = re.compile(r"^\d{6}$")


def _ok(data: Any, request_id: str) -> Dict[str, Any]:
    """构造统一成功响应信封。"""
    return {"code": "OK", "message": "success", "data": data, "requestId": request_id}


@router.get(
    "/funds/search",
    summary="基金模糊搜索",
    description=(
        "按 6 位代码、基金简称、拼音首字母或全拼搜索公募基金。\n\n"
        "数据来自天天基金全量清单（进程内缓存，约 2.8 万只）；\n"
        "上游不可用时自动降级到本地已缓存的基金档案。"
    ),
)
def search_funds(
    request: Request,
    q: str = Query(..., min_length=1, max_length=30, description="关键字：代码 / 名称 / 拼音"),
    limit: int = Query(10, ge=1, le=20, description="候选数量上限"),
    category: str = Query("ALL", max_length=32, description="分类 key，ALL 为全部"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """基金搜索。

    Returns:
        统一信封，``data`` 为 ``{items, total, warnings}``。

    Example:
        GET /api/v1/funds/search?q=易方达消费&limit=10&category=MIXED
    """
    try:
        query = FundSearchQuery(q=q, limit=limit, category=category)
    except Exception as exc:  # noqa: BLE001 - pydantic 校验错误转业务错误
        raise InvalidParamError(
            f"搜索参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    items, warnings, total = container.fund_service.search(session, query)
    return _ok(
        {"items": [i.model_dump() for i in items], "total": total, "warnings": warnings},
        request_id,
    )


@router.get(
    "/funds/categories",
    summary="基金分类树",
    description=(
        "返回基金分类（按支付宝/蚂蚁财富的一级分类 + 天天基金细分类整理）。\n\n"
        "一级：全部 / 股票型 / 混合型 / 债券型 / 指数型 / QDII / 货币型 / FOF / 场内ETF / 其他；\n"
        "另有债券型、指数型、混合型、QDII、货币型、FOF 的二级细分。\n\n"
        "注：天天基金清单里 ETF 与其联接基金混在「指数型」等分类中，"
        "「场内ETF」按名称（名称含 ETF 且不含「联接」）判定。"
    ),
)
def get_fund_categories(
    request: Request,
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """基金分类树。"""
    return _ok({"groups": container.fund_service.categories()}, request_id)


@router.get(
    "/funds/search-history",
    summary="基金搜索历史",
    description="按匿名 clientId 返回最近 10 条基金搜索历史（倒序）。",
)
def get_fund_search_history(
    request: Request,
    clientId: str = Query(..., min_length=1, max_length=64, description="匿名客户端 ID"),
    limit: int = Query(10, ge=1, le=20, description="返回条数上限"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """基金搜索历史。"""
    rows = container.fund_service.list_history(session, clientId, limit)
    items = [
        {"code": r.code, "name": r.name, "category": r.category} for r in rows
    ]
    return _ok({"items": items, "total": len(items)}, request_id)


@router.post(
    "/funds/search-history",
    summary="记录基金搜索历史",
    description="记录一次基金搜索；同一只基金只保留最新一条，最多保留 10 条。",
)
def post_fund_search_history(
    request: Request,
    payload: FundSearchHistoryCreate = Body(...),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """记录基金搜索历史。"""
    container.fund_service.record_search(
        session, payload.clientId, payload.code, payload.name, payload.category
    )
    return _ok({"recorded": True}, request_id)


@router.delete(
    "/funds/search-history",
    summary="删除一条基金搜索历史",
    description=(
        "按 (clientId, code) 精确删除一条记录，只影响该匿名身份下的这一条；\n"
        "删除幂等，记录不存在时返回 `deleted=0`。"
    ),
)
def delete_fund_search_history(
    request: Request,
    clientId: str = Query(..., min_length=1, max_length=64, description="匿名客户端 ID"),
    code: str = Query(..., min_length=1, max_length=16, description="基金代码"),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """删除一条基金搜索历史。"""
    deleted = container.fund_service.delete_history(session, clientId, code)
    return _ok({"deleted": deleted}, request_id)


@router.get(
    "/funds/{code}/profile",
    summary="基金档案卡",
    description=(
        "返回基金的基本信息：分类、成立日（以首个净值日近似）、最新净值与日涨跌、\n"
        "近 1/3/6/12 月收益、基金规模与报告期、现任基金经理、申购费率与最小申购金额、\n"
        "资产配置、持有人结构、业绩评价分与前十大重仓股代码。\n\n"
        "口径提醒：规模 / 资产配置 / 持有人结构为**最近报告期**数据，\n"
        "阶段收益率来自第三方快照，以基金公司公告为准。"
    ),
)
def get_fund_profile(
    request: Request,
    code: str,
    access: None = Depends(require_module("fund-nav", "data_display")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """基金档案卡。

    Example:
        GET /api/v1/funds/110022/profile
    """
    if not _FUND_CODE_RE.match(code or ""):
        raise InvalidParamError("基金代码必须是 6 位数字", detail=f"code={code!r}")
    data = container.fund_service.get_profile(session, code)
    return _ok(data.model_dump(), request_id)


@router.get(
    "/funds/{code}/nav-chart",
    summary="基金净值走势与历史位置",
    description=(
        "返回区间内的单位净值、累计净值、复权净值，叠加 MA120 / MA250 均线、\n"
        "P80 / 中位 / P20 历史位置线与当前位置标签（三条线等距）。\n\n"
        "**口径提醒**：三条水平线是净值相对自身历史的位置分位，\n"
        "不是 PE/PB 估值，不能据此判断基金贵贱。基金没有 PE/PB；\n"
        "指数基金的真实估值应看所跟踪指数的 PE/PB 分位。\n\n"
        "默认口径为累计净值（不会因分红出现假跌）。"
    ),
)
def get_fund_nav_chart(
    request: Request,
    code: str,
    start: str = Query(..., description="起始日期 YYYY-MM-DD"),
    end: str = Query(..., description="结束日期 YYYY-MM-DD"),
    navType: str = Query("CUMULATIVE", description="净值口径：CUMULATIVE / UNIT / ADJUSTED"),
    highPercentile: float = Query(0.8, ge=0.5, le=1.0, description="高位分位，默认 0.8"),
    lowPercentile: float = Query(0.2, ge=0.0, le=0.5, description="低位分位，默认 0.2"),
    access: None = Depends(require_module("fund-nav", "data_display")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """基金净值走势。

    Returns:
        统一信封，``data`` 为 ``FundNavChartData``。

    Example:
        GET /api/v1/funds/110022/nav-chart?start=2021-11-08&end=2026-11-08&navType=CUMULATIVE
    """
    if not _FUND_CODE_RE.match(code or ""):
        raise InvalidParamError("基金代码必须是 6 位数字", detail=f"code={code!r}")
    try:
        # 分位点以字符串传入，让 DTO 内部转 Decimal，避免 float 精度噪声。
        query = FundNavChartQuery(
            start=start,
            end=end,
            navType=navType,
            highPercentile=str(highPercentile),
            lowPercentile=str(lowPercentile),
        )
    except Exception as exc:  # noqa: BLE001
        raise InvalidParamError(
            f"图表参数不合法：{clean_validation_message(exc)}", detail=repr(exc)
        ) from exc

    data = container.fund_service.get_nav_chart(session, code, query)
    return _ok(data.model_dump(), request_id)


@router.post(
    "/funds/{code}/dca-backtest",
    summary="模拟定投回测与多方案对比",
    description=(
        "按交易日模拟每日 / 每周 / 每两周 / 每月定投，对比定额与慧定投式智能扣款。\n\n"
        "**周期规则**（参照支付宝《基金定投协议》）：扣款日遇非交易日顺延至下一交易日，\n"
        "顺延后与下一期重合只扣一次，起始日不扣款；周投可指定周几，月投可指定 1~28 号。\n\n"
        "**智能扣款**：T-1 日参考价（沪深300 / 中证500 / 创业板指，或基金自身复权净值）\n"
        "相对 180/250/500 日均线的偏离，叠加近 10 日振幅过滤，扣款率 60%~210%。\n\n"
        "**口径**：按复权净值模拟红利再投资，未计申赎费、税费与滑点；\n"
        "年化用 XIRR；另做多起点稳健性检验。历史回测不构成投资建议。"
    ),
)
def run_dca_backtest(
    request: Request,
    code: str,
    body: DcaBacktestQuery = Body(...),
    access: None = Depends(require_module("dca", "dca")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """多方案定投回测。

    Example:
        POST /api/v1/funds/110022/dca-backtest
        {"start":"2019-01-01","end":"2026-11-08","plans":[
          {"id":"daily","frequency":"DAILY","strategy":"FIXED","baseAmount":100},
          {"id":"weekly","frequency":"WEEKLY","weekday":2,"strategy":"FIXED","baseAmount":500},
          {"id":"smart","frequency":"MONTHLY","dayOfMonth":5,
           "strategy":"MA_INDEX","indexCode":"HS300","maWindow":250,"baseAmount":2000}
        ]}
    """
    if not _FUND_CODE_RE.match(code or ""):
        raise InvalidParamError("基金代码必须是 6 位数字", detail=f"code={code!r}")
    data = container.dca_service.run(session, code, body)
    return _ok(data.model_dump(), request_id)


@router.post(
    "/funds/compare",
    summary="多基金对比",
    description=(
        "对 2~4 只基金做同区间对比。\n\n"
        "**归一化**：不同基金净值量级不同，不能直接叠加；以共同可比起点"
        "（最晚成立基金的净值起始日）归一为累计收益率（0% 起点），只取所有基金"
        "都有净值的共同交易日。\n\n"
        "**指标**：区间收益率、年化、最大回撤、年化波动率、夏普比率、上涨交易日占比、"
        "阶段涨幅（近 1/3/6 月、1/3 年），另给出**日收益率相关性矩阵**"
        "（用于判断几只基金是否重复配置）。\n\n"
        "**基准**：可叠加沪深300 / 中证500 / 创业板指。\n\n"
        "口径：复权净值（含红利再投资），未计申赎费与税费；夏普按 1.5% 无风险利率估算。"
        "历史业绩不代表未来，不构成投资建议。"
    ),
)
def compare_funds(
    request: Request,
    body: FundCompareQuery = Body(...),
    access: None = Depends(require_module("fund-compare", "fund_compare")),
    session: Session = Depends(get_session),
    container: Container = Depends(get_container),
    request_id: str = Depends(get_request_id),
) -> Dict[str, Any]:
    """多基金对比。

    Example:
        POST /api/v1/funds/compare
        {"codes":["110022","012708"],"years":3,"benchmark":"HS300"}
    """
    data = container.compare_service.run(session, body)
    return _ok(data.model_dump(), request_id)
