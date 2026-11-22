"""管理员登录与权限管理 DTO（AI 分析分支）。"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Role = Literal["ADMIN", "USER"]


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class CurrentUser(BaseModel):
    id: int
    username: str
    role: Role
    displayName: str = ""
    enabled: bool = True


class LoginResponse(CurrentUser):
    token: str
    expiresIn: int


class UserItem(CurrentUser):
    createdAt: str = ""


class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: Role = "USER"
    displayName: str = Field(default="", max_length=64)


class UserUpdate(BaseModel):
    displayName: Optional[str] = Field(default=None, max_length=64)
    role: Optional[Role] = None
    enabled: Optional[bool] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)


class ModulePermissionItem(BaseModel):
    moduleKey: str
    #: 中文展示名（前端表格统一显示中文，不暴露英文 key）
    name: str = ""
    allowed: bool


class ModulePermissionResponse(BaseModel):
    role: Role
    items: List[ModulePermissionItem]


class ModulePermissionUpdate(BaseModel):
    role: Role = "USER"
    items: List[ModulePermissionItem]


class FeatureFlagItem(BaseModel):
    featureKey: str
    name: str
    enabled: bool


class FeatureFlagUpdate(BaseModel):
    enabled: bool


class ServiceControlRequest(BaseModel):
    """服务控制请求。action 用字面量约束，杜绝任意命令注入。"""

    action: Literal["restart", "stop", "start"]


class ServiceInstanceItem(BaseModel):
    name: str
    port: int
    running: bool
    pid: Optional[int] = None


class ServiceControlResponse(BaseModel):
    action: str
    accepted: bool
    message: str
