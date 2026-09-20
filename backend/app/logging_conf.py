"""结构化日志与 requestId 中间件。

用途: 配置 JSON 行日志，并为每个请求注入 requestId。
模块: logging_conf
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: starlette, python-json 不自带 -> 使用标准库 json

隐私约定:
    日志中禁止出现密码、token、完整身份证、银行卡号。
    本模块提供 ``mask_secret`` 供其它模块复用。
"""

from __future__ import annotations

import json
import logging
import sys
import uuid
from typing import Any, Dict

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.types import ASGIApp

#: 需要脱敏的字段名（小写匹配）
SENSITIVE_KEYS = {
    "password", "passwd", "pwd", "token", "access_token", "apikey", "api_key",
    "authorization", "secret", "idcard", "id_card", "cardno", "bankcard",
}


def mask_secret(value: Any, keep: int = 4) -> str:
    """对敏感字符串脱敏，仅保留首尾少量字符。

    Args:
        value: 原始值。
        keep: 首尾各自保留的字符数。

    Returns:
        脱敏后的字符串；空值返回空串。

    Example:
        >>> mask_secret("D43BF722C8E33BDC")
        'D43B...3BDC'
    """
    if value is None:
        return ""
    s = str(value)
    if len(s) <= keep * 2:
        return "***"
    return f"{s[:keep]}...{s[-keep:]}"


def sanitize(payload: Dict[str, Any]) -> Dict[str, Any]:
    """递归清洗字典中的敏感字段。"""
    clean: Dict[str, Any] = {}
    for k, v in payload.items():
        if k.lower() in SENSITIVE_KEYS:
            clean[k] = mask_secret(v)
        elif isinstance(v, dict):
            clean[k] = sanitize(v)
        else:
            clean[k] = v
    return clean


class JsonFormatter(logging.Formatter):
    """把日志记录渲染成单行 JSON，便于采集。"""

    def format(self, record: logging.LogRecord) -> str:
        """格式化单条日志。"""
        payload: Dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        rid = getattr(record, "request_id", None)
        if rid:
            payload["requestId"] = rid
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(sanitize(extra))
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    """初始化根日志器。

    Args:
        level: 日志级别字符串。

    Returns:
        None
    """
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())
    # 降低第三方库噪声
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """为每个请求注入/透传 requestId，并记录访问日志。

    请求头未携带 ``X-Request-Id`` 时自动生成 UUID4；
    响应头始终回写 ``X-Request-Id``，便于前后端联调对账。
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        """处理单个请求。"""
        rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response
