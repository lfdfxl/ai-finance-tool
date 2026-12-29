"""国债收益率数据源（东方财富数据中心公开接口）。

用途: 为「指数位置」的股债利差提供 10 年期国债收益率日序列。
模块: datasource.treasury
作者: WorkBuddy
创建/更新时间: 2026-12-29
依赖: httpx

实测口径（2026-12-29）:
    GET https://datacenter.eastmoney.com/api/data/get
    type=RPTA_WEB_TREASURYYIELD，字段 ``EMM00166466`` 为中国国债收益率 10 年。
    分页参数是 ``p``（页码）与 ``ps``（页大小，实测上限 500；``pageNumber`` /
    ``pageSize`` 无效）。按 ``SOLAR_DATE`` 倒序返回，共约 9420 行（1990 起）。

合规: 公开网页接口、无需登录；token 为站点公开的数据中心令牌（非账号凭据）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import List, Optional

import httpx

_URL = "https://datacenter.eastmoney.com/api/data/get"
#: 站点公开的数据中心令牌（与 akshare 等公开实现一致），不是账号凭据
_TOKEN = "894050c76af8597a853f5b408b759f5d"
_TYPE = "RPTA_WEB_TREASURYYIELD"
#: 中国国债收益率 10 年
_FIELD_10Y = "EMM00166466"
#: 单页上限（实测请求更大值也只返回 500 行）
_PAGE_SIZE = 500
#: 翻页间隔（秒），避免被判为高频抓取
_PAGE_GAP = 0.15

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://data.eastmoney.com/cjsj/zmgzsyl.html",
}


class TreasuryDataSourceError(Exception):
    """上游不可达或返回结构不符。"""


@dataclass(frozen=True)
class TreasuryYieldPoint:
    """某交易日的 10 年期国债收益率。"""

    trade_date: str
    yield_10y: Decimal


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "" or value == "-":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


class TreasuryYieldDataSource:
    """10 年期国债收益率取数实现。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 单次请求重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
    """

    name = "eastmoney:treasury-yield"
    license_note = "东方财富公开网页接口；非官方承诺的开放 API，请控制调用频率。"

    def __init__(
        self,
        timeout: float = 20.0,
        max_retries: int = 2,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self._owns_client = client is None
        self._client: Optional[httpx.Client] = client

    @property
    def client(self) -> httpx.Client:
        """按需创建客户端（httpx.Client 构造较慢，不在容器初始化时建）。"""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout, follow_redirects=True, headers=_HEADERS
            )
        return self._client

    def close(self) -> None:
        """释放自建客户端。"""
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None

    def available(self) -> bool:
        """数据源是否可用（供健康检查展示）。"""
        return True

    def fetch_history(self, start: date) -> List[TreasuryYieldPoint]:
        """取 ``start`` 起的 10 年期国债收益率，按日期升序。

        上游按日期倒序分页返回，因此从第 1 页往后翻，直到遇到早于 ``start``
        的日期即停，不会把 1990 年以来的全量都拉回来。

        Args:
            start: 起始日期（含）。

        Returns:
            收益率点列表（按日期升序）。

        Raises:
            TreasuryDataSourceError: 上游不可达或首屏为空。
        """
        start_text = start.isoformat()
        points: List[TreasuryYieldPoint] = []
        page = 1
        total_pages = 1
        while page <= total_pages:
            payload = self._get_json(page)
            result = payload.get("result") or {}
            rows = result.get("data") or []
            if page == 1:
                if not rows:
                    raise TreasuryDataSourceError("国债收益率首屏为空")
                total_pages = int(result.get("pages") or 1)
            reached_start = False
            for row in rows:
                day = str(row.get("SOLAR_DATE") or "")[:10]
                if len(day) != 10:
                    continue
                if day < start_text:
                    reached_start = True
                    continue
                value = _dec(row.get(_FIELD_10Y))
                if value is None or value <= 0:
                    continue
                points.append(TreasuryYieldPoint(trade_date=day, yield_10y=value))
            if reached_start:
                break
            page += 1
            if page <= total_pages:
                time.sleep(_PAGE_GAP)
        points.sort(key=lambda p: p.trade_date)
        return points

    # ------------------------------------------------------------------ 内部请求
    def _get_json(self, page: int) -> dict:
        params = {
            "type": _TYPE,
            "sty": "ALL",
            "st": "SOLAR_DATE",
            "sr": "-1",
            "token": _TOKEN,
            "p": page,
            "ps": _PAGE_SIZE,
        }
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(_URL, params=params)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.8 * (attempt + 1))
        raise TreasuryDataSourceError(
            f"请求失败：第 {page} 页（{type(last).__name__}: {last}）"
        )
