"""数据库连接配置 DTO（仅管理端口使用）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DbConfigRequest(BaseModel):
    """管理员提交的数据库连接参数。"""

    backend: Literal["sqlite", "mysql", "postgresql"] = Field(
        default="sqlite", description="数据库类型"
    )
    host: str = Field(default="", max_length=255, description="数据库地址")
    port: int = Field(default=0, ge=0, le=65535, description="端口，0 表示默认")
    name: str = Field(default="", max_length=128, description="库名；SQLite 时为文件路径")
    user: str = Field(default="", max_length=128, description="用户名")
    password: str = Field(default="", max_length=512, description="密码（只写不回显）")
