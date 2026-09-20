"""股票搜索与历史记录相关 DTO。

用途: 定义搜索、搜索历史的入参与出参模型，含严格校验。
模块: dto.stock
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: pydantic, app.domain.enums
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.enums import MARKET_CURRENCY, Market

#: 市场筛选参数（ALL 表示不限）
MarketFilter = Literal["ALL", "A_SHARE", "HK"]

#: 拼音首字母 / 名称 / 代码的通用关键字正则（长度 1..20，禁止控制字符）
_KEYWORD_RE = re.compile(r"^[0-9A-Za-z\u4e00-\u9fff.\-]+$")

#: clientId 允许的字符（UUID4 或等价长度随机串）
_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")


class StockBrief(BaseModel):
    """搜索候选 / 搜索结果中的单只证券。

    Attributes:
        market: 市场。
        code: 证券代码。
        name: 证券简称。
        pinyin: 拼音首字母（大写）。
        currency: 交易币种。
        source: 该条结果的来源标识，便于前端展示与排障。
    """

    model_config = ConfigDict(use_enum_values=True)

    market: Market = Field(description="市场：A_SHARE / HK")
    code: str = Field(description="证券代码")
    name: str = Field(description="证券简称")
    pinyin: Optional[str] = Field(default=None, description="拼音首字母")
    currency: str = Field(default="CNY", description="交易币种")
    source: str = Field(default="", description="数据来源标识")

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str, info) -> str:
        """校验代码长度需符合所属市场的约束（A 股 6 位、港股 5 位）。"""
        market = info.data.get("market")
        v = v.strip()
        if market == Market.A_SHARE and len(v) != 6:
            raise ValueError("A 股代码必须为 6 位")
        if market == Market.HK and len(v) != 5:
            raise ValueError("港股代码必须为 5 位")
        return v


class StockSearchQuery(BaseModel):
    """GET /api/v1/stocks/search 的查询参数。

    Attributes:
        q: 关键字，支持代码 / 名称 / 拼音首字母，1..20 字符。
        market: 市场筛选，默认 ALL。
        limit: 返回候选数量上限，1..20，默认 10。
    """

    q: str = Field(min_length=1, max_length=20, description="搜索关键字")
    market: MarketFilter = Field(default="ALL", description="市场筛选")
    limit: int = Field(default=10, ge=1, le=20, description="候选数量上限")

    @field_validator("q")
    @classmethod
    def _check_q(cls, v: str) -> str:
        """去除首尾空白并校验字符集。"""
        v = v.strip()
        if not v:
            raise ValueError("搜索关键字不能为空")
        if not _KEYWORD_RE.match(v):
            raise ValueError("搜索关键字包含不支持的字符")
        return v


class SearchHistoryItem(BaseModel):
    """一条搜索历史。

    Attributes:
        market: 市场。
        code: 证券代码。
        name: 证券简称。
        searchedAt: 搜索时间（UTC，ISO8601，带 Z 后缀）。
    """

    model_config = ConfigDict(use_enum_values=True)

    market: Market
    code: str
    name: str
    searchedAt: datetime


class SearchHistoryCreate(BaseModel):
    """POST /api/v1/search-history 的请求体。

    Attributes:
        clientId: 前端生成的匿名 ID。
        market: 市场。
        code: 证券代码。
        name: 证券简称。
    """

    model_config = ConfigDict(use_enum_values=True)

    clientId: str = Field(min_length=8, max_length=64, description="匿名客户端 ID")
    market: Market = Field(description="市场：A_SHARE / HK")
    code: str = Field(min_length=1, max_length=16, description="证券代码")
    name: str = Field(min_length=1, max_length=64, description="证券简称")

    @field_validator("clientId")
    @classmethod
    def _check_client(cls, v: str) -> str:
        """校验 clientId 形态，防止注入超长/非法串。"""
        v = v.strip()
        if not _CLIENT_ID_RE.match(v):
            raise ValueError("clientId 格式不合法")
        return v

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str, info) -> str:
        """按市场校验代码长度。"""
        market = info.data.get("market")
        v = v.strip()
        expected = MARKET_CURRENCY.get(market)  # 仅用于触发枚举校验
        if market == Market.A_SHARE and len(v) != 6:
            raise ValueError("A 股代码必须为 6 位")
        if market == Market.HK and len(v) != 5:
            raise ValueError("港股代码必须为 5 位")
        return v


class SearchHistoryQuery(BaseModel):
    """GET /api/v1/search-history 的查询参数。

    Attributes:
        clientId: 匿名客户端 ID。
        limit: 返回条数，1..20，默认 5（需求：展示最近 5 条）。
    """

    clientId: str = Field(min_length=8, max_length=64)
    limit: int = Field(default=5, ge=1, le=20)

    @field_validator("clientId")
    @classmethod
    def _check_client(cls, v: str) -> str:
        """校验 clientId 形态。"""
        v = v.strip()
        if not _CLIENT_ID_RE.match(v):
            raise ValueError("clientId 格式不合法")
        return v


class SearchResultData(BaseModel):
    """搜索接口返回体。

    Attributes:
        items: 候选列表。
        total: 候选总数。
    """

    items: List[StockBrief] = Field(default_factory=list)
    total: int = 0


class SearchHistoryData(BaseModel):
    """搜索历史接口返回体。

    Attributes:
        items: 历史列表（按 searchedAt 倒序）。
        total: 该 clientId 的历史总数。
        limit: 保留上限。
    """

    items: List[SearchHistoryItem] = Field(default_factory=list)
    total: int = 0
    limit: int = 20
