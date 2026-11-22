"""大模型厂商与模型配置 DTO（AI 分析分支）。

约定:
    - 入参里的 ``apiKey`` 只在请求体中出现：存在则加密入库，不回显；
      更新时省略或传空字符串表示"沿用原密钥"。
    - 出参只给 ``apiKeyHint``（末四位），任何接口都不返回明文密钥。
    - ``reasoning`` 限定 off/low/medium/high；``contextWindow`` 默认 128k。
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

ReasoningLevel = Literal["off", "low", "medium", "high"]


class VendorOption(BaseModel):
    vendor: str
    label: str
    baseUrl: str = ""
    isLocal: bool = False
    sampleModels: List[str] = Field(default_factory=list)
    hint: str = ""
    reasoningStyle: str = "openai"


class ProviderItem(BaseModel):
    id: int
    vendor: str
    vendorLabel: str = ""
    name: str
    baseUrl: str
    apiKeyHint: str = ""
    hasApiKey: bool = False
    enabled: bool = True
    isLocal: bool = False
    timeoutSeconds: int = 60
    modelCount: int = 0
    createdAt: str = ""


class ProviderCreate(BaseModel):
    vendor: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    baseUrl: str = Field(min_length=1, max_length=255)
    apiKey: str = Field(default="", max_length=512)
    timeoutSeconds: int = Field(default=60, ge=5, le=300)
    isLocal: bool = False
    enabled: bool = True


class ProviderUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    baseUrl: Optional[str] = Field(default=None, min_length=1, max_length=255)
    #: 不传或空字符串 = 不修改；非空 = 覆盖为新密钥
    apiKey: Optional[str] = Field(default=None, max_length=512)
    timeoutSeconds: Optional[int] = Field(default=None, ge=5, le=300)
    enabled: Optional[bool] = None
    isLocal: Optional[bool] = None


class ProviderTestRequest(BaseModel):
    """测试连接：可以测"还没保存的表单"，也可以测已保存配置。"""

    baseUrl: str = Field(min_length=1, max_length=255)
    apiKey: str = Field(default="", max_length=512)
    isLocal: bool = False
    #: 给了 id 且 apiKey 为空时，用库里已存的密钥
    providerId: Optional[int] = Field(default=None, ge=1)


class ProviderTestResponse(BaseModel):
    ok: bool
    message: str
    models: List[str] = Field(default_factory=list)


class ModelItem(BaseModel):
    modelKey: str
    name: str
    providerId: int
    providerName: str = ""
    upstreamModel: str = ""
    contextWindow: int = 131072
    reasoning: ReasoningLevel = "off"
    temperature: str = ""
    maxTokens: int = 0
    isDefault: bool = False
    enabled: bool = True


class ModelCreate(BaseModel):
    providerId: int = Field(ge=1)
    upstreamModel: str = Field(min_length=1, max_length=128)
    displayName: str = Field(default="", max_length=128)
    contextWindow: int = Field(default=131072, ge=1024, le=2_000_000)
    reasoning: ReasoningLevel = "off"
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    maxTokens: int = Field(default=0, ge=0, le=200_000)
    enabled: bool = True
    isDefault: bool = False


class ModelUpdate(BaseModel):
    displayName: Optional[str] = Field(default=None, max_length=128)
    contextWindow: Optional[int] = Field(default=None, ge=1024, le=2_000_000)
    reasoning: Optional[ReasoningLevel] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    maxTokens: Optional[int] = Field(default=None, ge=0, le=200_000)
    enabled: Optional[bool] = None
    isDefault: Optional[bool] = None


class BatchModelCreate(BaseModel):
    """从「拉取模型列表」里勾选多个模型，一次性入库。"""

    providerId: int = Field(ge=1)
    models: List[str] = Field(min_length=1, max_length=50)
    contextWindow: int = Field(default=131072, ge=1024, le=2_000_000)
    reasoning: ReasoningLevel = "off"


class ChatTestMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = "user"
    content: str = Field(min_length=1, max_length=8000)


class ChatTestRequest(BaseModel):
    """管理员在配置页做一次真实对话，确认模型确实可用。"""

    modelKey: str = Field(min_length=1, max_length=64)
    messages: List[ChatTestMessage] = Field(min_length=1, max_length=20)


class ChatTestResponse(BaseModel):
    reply: str
    model: str = ""
    latencyMs: int = 0
    reasoning: str = ""
