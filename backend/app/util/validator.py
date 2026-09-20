"""输入校验工具。

用途: 提供跨层复用的路径/查询参数校验，避免控制器内散落校验逻辑。
模块: util.validator
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: app.errors, app.domain.enums
"""

from __future__ import annotations

import re
from datetime import date
from typing import Optional

from app.domain.enums import CODE_LENGTH, Market
from app.errors import InvalidParamError

#: 严格日期格式 YYYY-MM-DD
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_code(market: Market, code: str) -> str:
    """校验并归一化证券代码。

    Args:
        market: 市场枚举。
        code: 待校验代码。

    Returns:
        去空白、去市场后缀后的纯代码。

    Raises:
        InvalidParamError: 市场不支持、格式错误或长度不符。

    Example:
        >>> validate_code(Market.A_SHARE, "600000")
        '600000'
        >>> validate_code(Market.HK, "00700")
        '00700'
        >>> validate_code(Market.A_SHARE, "60000")  # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
        ...
        app.errors.InvalidParamError: ...
    """
    raw = (code or "").strip().upper()
    # 容忍携带后缀的写法：600000.SH / 00700.HK
    if "." in raw:
        raw = raw.split(".", 1)[0]

    if market not in CODE_LENGTH:
        raise InvalidParamError(f"不支持的市场类型：{market}")

    low, high = CODE_LENGTH[market]
    if not raw.isdigit():
        raise InvalidParamError(f"证券代码必须为纯数字，收到 {code!r}")
    if not (low <= len(raw) <= high):
        raise InvalidParamError(f"{market.value} 代码长度必须为 {low} 位，收到 {code!r}")
    return raw


def parse_date(value: str, field: str = "date") -> date:
    """解析严格格式的日期字符串。

    Args:
        value: ``YYYY-MM-DD`` 字符串。
        field: 字段名，用于错误提示。

    Returns:
        ``datetime.date``。

    Raises:
        InvalidParamError: 格式不正确或日期非法。

    Example:
        >>> parse_date("2026-09-15").isoformat()
        '2026-09-15'
    """
    raw = (value or "").strip()
    if not _DATE_RE.match(raw):
        raise InvalidParamError(f"{field} 必须为 YYYY-MM-DD 格式，收到 {value!r}")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise InvalidParamError(f"{field} 不是合法日期：{value!r}") from exc


def parse_optional_date(value: Optional[str], field: str = "date") -> Optional[date]:
    """解析可选日期。"""
    if value is None or value == "":
        return None
    return parse_date(value, field)


def clean_validation_message(exc: Exception) -> str:
    """把 pydantic 的校验异常压缩成一句面向用户的中文提示。

    不使用 ``str(exc)``，因为它会带上 ``input_value=...`` 等内部细节，
    既冗长又可能回显用户原始输入。

    Args:
        exc: 捕获到的异常，通常是 ``pydantic.ValidationError``。

    Returns:
        简洁的中文提示，例如 ``"highPercentile: Input should be less than or equal to 1"``。

    Example:
        >>> from pydantic import ValidationError
        >>> clean_validation_message(ValueError("boom"))
        'boom'
    """
    errors = getattr(exc, "errors", None)
    if not callable(errors):
        return str(exc)

    parts: list[str] = []
    for err in errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if isinstance(p, (str, int)))
        msg = err.get("msg", "取值不合法")
        parts.append(f"{loc}：{msg}" if loc else str(msg))
    return "；".join(parts) if parts else "参数校验失败"
