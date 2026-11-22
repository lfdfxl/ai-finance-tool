"""VIP 用户组与 AI 调用 DTO（AI 分析分支）。

入参一律用 Pydantic 约束（长度、正则白名单、数值区间），非法输入在进入
业务层之前就被拒绝；出参不包含 password_hash 等敏感字段。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

#: 账号白名单：只允许字母数字与 _.@-，从入口杜绝引号、分号、注释符等注入素材
USERNAME_PATTERN = r"^[A-Za-z0-9_.@-]{2,64}$"

CallStatus = Literal["OK", "ERROR"]


class VipUserItem(BaseModel):
    id: int
    username: str
    displayName: str = ""
    enabled: bool = True
    quotaTotal: int = 0
    quotaDaily: int = 0
    quotaUsed: int = 0
    remaining: int = 0
    todayUsed: int = 0
    models: List[str] = Field(default_factory=list)
    note: str = ""
    lastCallAt: str = ""
    createdAt: str = ""


class VipUserCreate(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=8, max_length=128)
    displayName: str = Field(default="", max_length=64)
    quotaTotal: int = Field(default=200, ge=-1, le=1_000_000)
    quotaDaily: int = Field(default=50, ge=-1, le=100_000)
    note: str = Field(default="", max_length=200)
    models: List[str] = Field(default_factory=list, max_length=50)


class VipUserUpdate(BaseModel):
    displayName: Optional[str] = Field(default=None, max_length=64)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    enabled: Optional[bool] = None
    quotaTotal: Optional[int] = Field(default=None, ge=-1, le=1_000_000)
    quotaDaily: Optional[int] = Field(default=None, ge=-1, le=100_000)
    note: Optional[str] = Field(default=None, max_length=200)


class VipQuotaUpdate(BaseModel):
    quotaTotal: int = Field(ge=-1, le=1_000_000)
    quotaDaily: int = Field(ge=-1, le=100_000)
    #: 传 True 时把已用次数清零（管理员给用户"续次数"用）
    resetUsed: bool = False


class VipModelScopeUpdate(BaseModel):
    models: List[str] = Field(default_factory=list, max_length=50)


class VipModelItem(BaseModel):
    modelKey: str
    name: str
    enabled: bool = True
    #: 该模型是否在目标 VIP 用户的授权范围内
    granted: bool = True
    #: 上下文窗口（token），前端可提示"这个模型能读多长"
    contextWindow: int = 131072
    #: 所属厂商显示名（同一模型名可能来自不同厂商）
    providerName: str = ""


class VipCallRecord(BaseModel):
    at: str
    model: str
    status: str
    latencyMs: int = 0
    promptChars: int = 0
    replyChars: int = 0
    error: str = ""


class VipUsage(BaseModel):
    quotaTotal: int
    quotaDaily: int
    quotaUsed: int
    remaining: int
    todayUsed: int
    todayRemaining: int
    models: List[VipModelItem] = Field(default_factory=list)
    recentCalls: List[VipCallRecord] = Field(default_factory=list)


class VipLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class VipLoginResponse(BaseModel):
    token: str
    expiresIn: int
    id: int
    username: str
    displayName: str = ""
    role: Literal["VIP"] = "VIP"


class VipChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class VipChatRequest(BaseModel):
    #: 不传则由服务端取该用户第一个可用模型
    model: Optional[str] = Field(default=None, max_length=64)
    messages: List[VipChatMessage] = Field(min_length=1, max_length=20)


class VipChatResponse(BaseModel):
    reply: str
    model: str
    configured: bool = True
    remaining: int = 0
    todayUsed: int = 0
    latencyMs: int = 0


class VipModelToggle(BaseModel):
    enabled: bool
