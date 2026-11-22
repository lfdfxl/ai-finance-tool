"""参考指数日线数据源（东财公开行情接口）。

用途: 为「慧定投式」智能定投提供 T-1 日的指数收盘价与均线数据。
模块: datasource.index
作者: WorkBuddy
创建/更新时间: 2026-11-08

实测口径（2026-11-08）:
    ``push2his.eastmoney.com/api/qt/stock/kline/get`` 一次可返回 5304 根日线
    （2005-01-04 起），足够 500 日均线的预热。klines 每行以逗号分隔，
    ``parts[0]`` 日期、``parts[2]`` 收盘价（与项目 eastmoney.py 的解析一致）。
    指数取**不复权**收盘点位，不需要复权。

合规: 公开网页接口、无需登录，非官方承诺的开放 API。原 data_sources 登记表已停用，
      来源说明仅保留在文档与代码中，不参与运行时逻辑。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

import httpx

#: 支持的参考指数（对齐支付宝慧定投的三个选项）
INDEXES: Dict[str, Dict[str, str]] = {
    "HS300": {"secid": "1.000300", "name": "沪深300"},
    "CSI500": {"secid": "1.000905", "name": "中证500"},
    "GEM": {"secid": "0.399006", "name": "创业板指"},
}

_HOSTS = (
    "https://push2his.eastmoney.com",
    "https://1.push2his.eastmoney.com",
    "https://2.push2his.eastmoney.com",
)

_KLINE_PATH = "/api/qt/stock/kline/get"
_TTL = 3600.0


class IndexDataSourceError(Exception):
    """指数上游返回了无法解析或明显不完整的内容。"""


@dataclass(frozen=True)
class IndexNavRow:
    """一条指数日线。"""

    trade_date: datetime
    close: Decimal


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


class IndexDataProvider:
    """取参考指数全历史日线（进程内 TTL 缓存）。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 失败重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
    """

    name = "eastmoney:index-kline"
    license_note = "东方财富公开行情接口；非官方承诺的开放 API。"

    def __init__(
        self,
        timeout: float = 15.0,
        max_retries: int = 2,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        # 延迟到首次请求才建客户端，理由同 FundDataProvider：httpx.Client() 的
        # SSL 上下文构建在本机约 4.1 秒，而测试每个用例都会新建 Container。
        self._owns_client = client is None
        self._client: Optional[httpx.Client] = client
        self._cache: Dict[str, Tuple[float, List[IndexNavRow]]] = {}

    @property
    def client(self) -> httpx.Client:
        """按需创建 HTTP 客户端（延迟理由见 ``__init__``）。"""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://quote.eastmoney.com/",
                },
            )
        return self._client

    def available(self) -> bool:
        return True

    def fetch_history(self, code: str, *, force: bool = False) -> List[IndexNavRow]:
        """取某指数的全历史日线，按日期升序。

        Args:
            code: ``HS300`` / ``CSI500`` / ``GEM``。
            force: 忽略进程内缓存强制刷新。

        Raises:
            IndexDataSourceError: 代码不支持、上游不可达或返回为空。
        """
        meta = INDEXES.get(code)
        if meta is None:
            raise IndexDataSourceError(f"不支持的参考指数：{code!r}")
        cached = self._cache.get(code)
        if not force and cached and (time.time() - cached[0]) < _TTL:
            return cached[1]

        params = {
            "secid": meta["secid"],
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
            "klt": 101,
            "fqt": 1,
            "beg": "20020101",
            "end": "20500101",
            "lmt": 10000,
        }
        last_error: Optional[Exception] = None
        payload: Optional[dict] = None
        for attempt in range(self.max_retries + 1):
            host = _HOSTS[attempt % len(_HOSTS)]
            try:
                response = self.client.get(host + _KLINE_PATH, params=params)
                response.raise_for_status()
                data = response.json()
                lines = (data.get("data") or {}).get("klines") or []
                if lines:
                    payload = data
                    break
                last_error = IndexDataSourceError("上游返回空 klines")
            except (httpx.HTTPError, OSError, ValueError) as exc:
                last_error = exc
            if attempt < self.max_retries:
                time.sleep(0.2 * (attempt + 1))
        if payload is None:
            raise IndexDataSourceError(f"指数日线暂不可用：{last_error}")

        rows: List[IndexNavRow] = []
        for line in (payload.get("data") or {}).get("klines") or []:
            parts = str(line).split(",")
            if len(parts) < 3:
                continue
            close = _dec(parts[2])
            if close is None:
                continue
            try:
                day = datetime.strptime(parts[0], "%Y-%m-%d")
            except ValueError:
                continue
            rows.append(IndexNavRow(trade_date=day, close=close))
        rows.sort(key=lambda r: r.trade_date)
        if not rows:
            raise IndexDataSourceError("指数日线解析后为空")
        self._cache[code] = (time.time(), rows)
        return rows

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None
