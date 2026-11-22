"""统一错误码与异常体系。

用途: 定义业务错误码、领域异常，并注册 FastAPI 全局异常处理器。
模块: errors
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: fastapi, pydantic

设计:
    所有异常最终都被渲染为统一响应 ``{code, message, data, requestId}``，
    其中 ``code`` 为字符串错误码（见 ``ErrorCode``），HTTP 状态码单独映射。
"""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    """业务错误码枚举。

    与 HTTP 状态码的映射见 ``ERROR_HTTP_STATUS``。
    """

    OK = "OK"
    INVALID_PARAM = "INVALID_PARAM"
    STOCK_NOT_FOUND = "STOCK_NOT_FOUND"
    NO_DATA = "NO_DATA"
    DATA_SOURCE_UNAVAILABLE = "DATA_SOURCE_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    UNAUTHORIZED = "UNAUTHORIZED"
    FORBIDDEN = "FORBIDDEN"
    INTERNAL_ERROR = "INTERNAL_ERROR"


#: 错误码 -> HTTP 状态码
ERROR_HTTP_STATUS: Dict[ErrorCode, int] = {
    ErrorCode.OK: 200,
    ErrorCode.INVALID_PARAM: 400,
    ErrorCode.STOCK_NOT_FOUND: 404,
    ErrorCode.NO_DATA: 404,
    ErrorCode.DATA_SOURCE_UNAVAILABLE: 503,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.INTERNAL_ERROR: 500,
}


class AppError(Exception):
    """可预期的业务异常基类。

    Args:
        code: 业务错误码。
        message: 面向用户的中文提示。
        detail: 可选的内部细节，仅写日志，不返回给前端。

    Example:
        >>> raise AppError(ErrorCode.STOCK_NOT_FOUND, "未找到该股票")
    """

    def __init__(self, code: ErrorCode, message: str, detail: Optional[Any] = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail
        self.http_status = ERROR_HTTP_STATUS.get(code, 500)


class InvalidParamError(AppError):
    """入参校验失败。"""

    def __init__(self, message: str, detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.INVALID_PARAM, message, detail)


class StockNotFoundError(AppError):
    """股票不存在。"""

    def __init__(self, message: str = "未找到该股票", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.STOCK_NOT_FOUND, message, detail)


class NoDataError(AppError):
    """指定区间内无可用数据。"""

    def __init__(self, message: str = "该时间范围内暂无数据", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.NO_DATA, message, detail)


class DataSourceUnavailableError(AppError):
    """全部数据源不可用。"""

    def __init__(self, message: str = "数据源暂时不可用，请稍后重试", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.DATA_SOURCE_UNAVAILABLE, message, detail)


class RateLimitedError(AppError):
    """上游限流。"""

    def __init__(self, message: str = "当前请求过于频繁，请稍后重试", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.RATE_LIMITED, message, detail)


class UnauthorizedError(AppError):
    """未登录或凭证无效。"""

    def __init__(self, message: str = "请先登录管理员账号", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.UNAUTHORIZED, message, detail)


class ForbiddenError(AppError):
    """已登录但无权限，或模块/功能被停用。"""

    def __init__(self, message: str = "没有访问权限", detail: Optional[Any] = None) -> None:
        super().__init__(ErrorCode.FORBIDDEN, message, detail)


def _request_id(request: Request) -> str:
    """从请求上下文取出 requestId（由中间件注入）。"""
    return getattr(request.state, "request_id", "-")


def register_exception_handlers(app: FastAPI) -> None:
    """向 FastAPI 应用注册全局异常处理器。

    Args:
        app: FastAPI 实例。

    Returns:
        None
    """

    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        rid = _request_id(request)
        # detail 只进日志，避免内部信息外泄
        logger.warning(
            "业务异常 code=%s rid=%s path=%s msg=%s detail=%s",
            exc.code, rid, request.url.path, exc.message, exc.detail,
        )
        return JSONResponse(
            status_code=exc.http_status,
            content={"code": exc.code.value, "message": exc.message, "data": None, "requestId": rid},
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _request_id(request)
        logger.info("入参校验失败 rid=%s path=%s errors=%s", rid, request.url.path, exc.errors())
        return JSONResponse(
            status_code=400,
            content={
                "code": ErrorCode.INVALID_PARAM.value,
                "message": "请求参数不合法，请检查后重试",
                "data": {"errors": _simplify(exc.errors())},
                "requestId": rid,
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        rid = _request_id(request)
        code = ErrorCode.INVALID_PARAM if exc.status_code < 500 else ErrorCode.INTERNAL_ERROR
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": code.value, "message": str(exc.detail), "data": None, "requestId": rid},
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        rid = _request_id(request)
        logger.exception("未预期异常 rid=%s path=%s", rid, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "code": ErrorCode.INTERNAL_ERROR.value,
                "message": "服务内部错误，请稍后重试",
                "data": None,
                "requestId": rid,
            },
        )


def _simplify(errors: list) -> list:
    """压缩 pydantic 校验错误，只保留定位与说明，避免回显用户原始输入。"""
    out = []
    for e in errors:
        loc = ".".join(str(p) for p in e.get("loc", ()) if p not in ("body", "query", "path"))
        out.append({"field": loc or "request", "reason": e.get("msg", "invalid")})
    return out
