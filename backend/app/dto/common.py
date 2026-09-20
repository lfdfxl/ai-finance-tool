"""统一响应信封与通用 DTO。

用途: 定义所有接口共享的 ``{code, message, data, requestId}`` 结构。
模块: dto.common
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: pydantic, app.errors
"""

from __future__ import annotations

from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """统一响应信封。

    Attributes:
        code: 业务错误码字符串，成功恒为 ``"OK"``。
        message: 面向用户的提示文案。
        data: 业务数据，失败时为 None。
        requestId: 服务端生成的请求追踪 ID，与响应头 ``X-Request-Id`` 一致。

    Example:
        >>> ApiResponse[dict](code="OK", message="success", data={"a": 1}, requestId="r-1")  # doctest: +SKIP
    """

    model_config = ConfigDict(populate_by_name=True)

    code: str = Field(default="OK", description="业务错误码")
    message: str = Field(default="success", description="提示信息")
    data: Optional[T] = Field(default=None, description="业务数据")
    requestId: str = Field(default="-", description="请求追踪 ID")


def ok(data: Any, request_id: str, message: str = "success") -> dict:
    """构造成功响应字典。

    Args:
        data: 业务数据（须已可 JSON 序列化）。
        request_id: 请求追踪 ID。
        message: 提示信息。

    Returns:
        符合统一信封的字典。

    Example:
        >>> ok({"n": 1}, "rid-1")
        {'code': 'OK', 'message': 'success', 'data': {'n': 1}, 'requestId': 'rid-1'}
    """
    return {"code": "OK", "message": message, "data": data, "requestId": request_id}
