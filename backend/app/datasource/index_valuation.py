"""指数估值数据源（中证指数官网公开接口）。

用途: 为「大盘 → 指数位置」提供指数 PE 历史与当日 PB / 股息率快照。
模块: datasource.index_valuation
作者: WorkBuddy
创建/更新时间: 2026-12-29
依赖: httpx

实测口径（2026-12-29）:
    1. 滚动市盈率历史
       GET https://www.csindex.com.cn/csindex-home/perf/indexCsiDsPe?indexCode=000300
       返回 ``[{"tradeDate":"20110628","indexName":"沪深300","peg":14.32}, ...]``，
       字段名是 ``peg``，值实为**滚动市盈率**（沪深300 2026-12-29 为 13.08）。
       一次返回全历史：000300 共 3851 个交易日，2011-06-28 起，约 300KB。
       已实测可用：000300 沪深300、000905 中证500、000906 中证800、000001 上证指数、
       000688 科创50（2020-07-06 起）。**399006 创业板指无数据**（深证系列不在该接口），
       中证800 必须用 000906，用 000800 取不到。
    2. 当日估值快照
       GET https://www.csindex.com.cn/csindex-home/data-service/indexValuation
       返回 8 个主要指数当天的 ``pe``（静态市盈率）/ ``pb`` / ``dp``（股息率）。
       **无历史**，且 ``pe`` 与上面的滚动市盈率不同源（沪深300 13.97 vs 13.08），
       因此本模块只取快照的 pb / dp，pe 一律用历史接口。

合规: 公开网页接口、无需登录；非官方承诺的开放 API，调用频率需克制
      （本项目按日落库，同日重复请求由上层缓存挡住）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

import httpx

#: 支持的指数（代码为中证官网口径；创业板指 399006 上游无 PE 历史，暂未纳入）
INDEXES: Dict[str, str] = {
    "000300": "沪深300",
    "000905": "中证500",
    "000906": "中证800",
    "000001": "上证指数",
    "000688": "科创50",
}

_BASE = "https://www.csindex.com.cn/csindex-home"
_PE_PATH = "/perf/indexCsiDsPe"
_SNAPSHOT_PATH = "/data-service/indexValuation"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Referer": "https://www.csindex.com.cn/",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class IndexValuationDataSourceError(Exception):
    """上游不可达或返回结构不符。"""


@dataclass(frozen=True)
class IndexPePoint:
    """指数某个交易日的滚动市盈率。"""

    trade_date: str
    pe: Decimal


@dataclass(frozen=True)
class IndexValuationSnapshot:
    """指数当日估值快照（PB / 股息率）。"""

    index_code: str
    trade_date: str
    pb: Optional[Decimal]
    dividend_yield: Optional[Decimal]


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "" or value == "-":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _iso_day(value: object) -> Optional[str]:
    """``20261229`` / ``2026-12-29`` → ``2026-12-29``；不合法返回 None。"""
    text = str(value or "").strip()[:10]
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return text
    return None


class IndexValuationDataSource:
    """中证指数官网估值取数实现。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 失败重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
    """

    name = "csindex:index-valuation"
    license_note = "中证指数有限公司公开网页接口；非官方承诺的开放 API，请控制调用频率。"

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

    # ------------------------------------------------------------------ PE 历史
    def fetch_pe_history(self, index_code: str) -> List[IndexPePoint]:
        """取某指数的滚动市盈率全历史，按日期升序。

        Args:
            index_code: ``000300`` / ``000905``。

        Returns:
            PE 点列表（按日期升序）；上游返回空序列时抛错，不返回空列表。

        Raises:
            IndexValuationDataSourceError: 代码不支持、上游不可达或返回为空。
        """
        if index_code not in INDEXES:
            raise IndexValuationDataSourceError(f"不支持的指数代码：{index_code!r}")
        payload = self._get_json(_PE_PATH, {"indexCode": index_code})
        rows = payload.get("data") or []
        points: List[IndexPePoint] = []
        for row in rows:
            day = _iso_day(row.get("tradeDate"))
            pe = _dec(row.get("peg"))
            if day is None or pe is None or pe <= 0:
                continue
            points.append(IndexPePoint(trade_date=day, pe=pe))
        if not points:
            raise IndexValuationDataSourceError(f"指数 PE 历史为空：{index_code}")
        points.sort(key=lambda p: p.trade_date)
        return points

    # ------------------------------------------------------------------ 当日快照
    def fetch_snapshot(self) -> List[IndexValuationSnapshot]:
        """取当日估值快照中**已支持指数**的 PB 与股息率。

        Returns:
            快照列表；上游未返回任何已支持指数时抛错。

        Raises:
            IndexValuationDataSourceError: 上游不可达或未覆盖已支持指数。
        """
        payload = self._get_json(_SNAPSHOT_PATH, {})
        data = payload.get("data") or {}
        trade_date = _iso_day(data.get("tradeDate"))
        rows = data.get("indexValuations") or []
        if trade_date is None or not rows:
            raise IndexValuationDataSourceError("指数估值快照为空或缺少交易日")

        by_name = {name: code for code, name in INDEXES.items()}
        out: List[IndexValuationSnapshot] = []
        for row in rows:
            code = by_name.get(str(row.get("indexName") or "").strip())
            if code is None:
                continue
            pb = _dec(row.get("pb"))
            dy = _dec(row.get("dp"))
            if pb is None and dy is None:
                continue
            out.append(
                IndexValuationSnapshot(
                    index_code=code,
                    trade_date=trade_date,
                    pb=pb,
                    dividend_yield=dy,
                )
            )
        if not out:
            raise IndexValuationDataSourceError("指数估值快照未覆盖已支持的指数")
        return out

    # ------------------------------------------------------------------ 内部请求
    def _get_json(self, path: str, params: dict) -> dict:
        url = _BASE + path
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(url, params=params)
                resp.raise_for_status()
                payload = resp.json()
                if str(payload.get("code")) != "200":
                    raise IndexValuationDataSourceError(
                        f"上游返回异常：{payload.get('msg')}"
                    )
                return payload
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.8 * (attempt + 1))
        raise IndexValuationDataSourceError(
            f"请求失败：{path}（{type(last).__name__}: {last}）"
        )
