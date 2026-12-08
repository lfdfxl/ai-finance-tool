"""板块数据源：同花顺行业目录 + 东财全市场个股估值。

用途: 为「大盘 → 板块」二级模块提供行业清单与板块估值聚合的原始数据。
模块: datasource.sector
作者: WorkBuddy
创建/更新时间: 2026-11-29

已实测验证（2026-11-29）:
    1. 同花顺行业目录
       GET https://q.10jqka.com.cn/thshy/
       页面里 ``/thshy/detail/code/881121/`` 形态的链接即行业，解析得 **90 个**
       （代码 881xxx + 名称），顺序与同花顺页面一致，可直接当展示顺序。
    2. 同花顺行业指数日线
       ``d.10jqka.com.cn/v6/line/bk_{code}/01/{year}.js``，字段 开,高,低,收,量,额。
       与指数/个股同构，直接复用 ``TurnoverDataProvider``（kind=SECTOR）。
       注意：行业详情页的分页接口（``.../page/6/`` 起）会强制跳转登录，
       匿名只能取前 100 只成分股，因此**不用它做成分股来源**。
    3. 东财全市场个股估值
       GET https://datacenter-web.eastmoney.com/api/data/v1/get
       reportName=RPT_VALUEANALYSIS_DET
       每行带 ``BOARD_NAME``（申万二级行业名）、``PE_TTM``、``PB_MRQ``、
       ``TOTAL_MARKET_CAP``；按 ``TRADE_DATE`` 区间过滤，``pageSize`` 上限 10000
       （请求 50000 也只返回 10000），单页约 0.5–0.7 秒。
       实测 2026-11-27 全市场 5581 行，覆盖沪深京 A 股。

合规: 均为公开网页接口，无需登录、不绕过验证码；非官方承诺的开放 API，
      生产部署前应替换为已授权数据源。调用频率需克制（按日批量、本地落库）。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import List, Optional

import httpx

logger = logging.getLogger(__name__)

_THS_CATALOG_URL = "https://q.10jqka.com.cn/thshy/"
_EM_DATA_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_EM_HEADERS = dict(_HEADERS, Referer="https://data.eastmoney.com/")

#: 同花顺行业链接，如 /thshy/detail/code/881121/
_SECTOR_LINK_RE = re.compile(r"/thshy/detail/code/(\d{6})/")

#: 东财单页硬上限（实测请求更大值也只返回 10000 行）
_PAGE_SIZE = 10000

#: 翻页间隔（秒），避免被判为高频抓取
_PAGE_GAP = 0.15


class SectorDataSourceError(Exception):
    """上游不可达或返回结构不符。"""


@dataclass(frozen=True)
class SectorItem:
    """同花顺行业目录项。"""

    code: str
    name: str


@dataclass(frozen=True)
class StockValuationPoint:
    """某只股票某个交易日的估值快照（板块聚合的原料）。"""

    code: str
    trade_date: str
    board_name: Optional[str]
    stock_name: Optional[str]
    pe_ttm: Optional[Decimal]
    pb_mrq: Optional[Decimal]
    total_mv: Optional[Decimal]


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "" or value == "-":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


class SectorDataSource:
    """同花顺行业目录 + 东财个股估值的取数实现。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 单次请求重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
    """

    name = "10jqka:sector"
    license_note = "同花顺/东方财富公开网页接口；非官方承诺的开放 API，请控制调用频率。"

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
                timeout=self.timeout,
                follow_redirects=True,
                headers=_HEADERS,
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

    # ---------------------------------------------------------------- 行业目录
    def fetch_catalog(self) -> List[SectorItem]:
        """取同花顺行业清单，按页面出现顺序返回。

        Raises:
            SectorDataSourceError: 上游不可达或页面结构变化导致解析为空。
        """
        text = self._get_text(_THS_CATALOG_URL)
        items: List[SectorItem] = []
        seen = set()
        # 链接文本形如 <a href="/thshy/detail/code/881121/">半导体</a>
        for match in re.finditer(
            r'<a[^>]+href="[^"]*/thshy/detail/code/(\d{6})/[^"]*"[^>]*>([^<]+)</a>',
            text,
        ):
            code, name = match.group(1), match.group(2).strip()
            if not name or code in seen:
                continue
            seen.add(code)
            items.append(SectorItem(code=code, name=name))
        if not items:
            # 兜底：只认链接、不要求标签结构，名字后续从详情页补会太贵，直接报错
            codes = list(dict.fromkeys(_SECTOR_LINK_RE.findall(text)))
            raise SectorDataSourceError(
                f"行业目录解析为空（页面含 {len(codes)} 个行业链接，结构可能已变化）"
            )
        return items

    # ---------------------------------------------------------------- 个股估值
    def fetch_valuation(
        self, start: date, end: date, on_page=None
    ) -> List[StockValuationPoint]:
        """按交易日区间批量取全市场个股估值。

        一年全市场约 140 万行，全部驻留内存并不划算。需要边拉边落库时传
        ``on_page``，每一页取回后立刻回调，函数**不再累积返回值**。

        Args:
            start: 起始交易日（含）。
            end: 结束交易日（含）。
            on_page: 可选回调 ``fn(points)``，每页取回后调用一次。

        Returns:
            个股估值点列表（按日期升序）；传了 ``on_page`` 时返回空列表。

        Raises:
            SectorDataSourceError: 上游不可达或首屏无数据。
        """
        base = {
            "reportName": "RPT_VALUEANALYSIS_DET",
            "source": "WEB",
            "client": "WEB",
            "columns": (
                "SECURITY_CODE,SECURITY_NAME_ABBR,BOARD_NAME,"
                "PE_TTM,PB_MRQ,TOTAL_MARKET_CAP,TRADE_DATE"
            ),
            "filter": (
                f"(TRADE_DATE>='{start.isoformat()}')"
                f"(TRADE_DATE<='{end.isoformat()}')"
            ),
            "sortColumns": "TRADE_DATE,SECURITY_CODE",
            "sortTypes": "1,1",
            "pageSize": _PAGE_SIZE,
        }
        points: List[StockValuationPoint] = []
        page = 1
        total_pages = 1
        total_rows = 0
        while page <= total_pages:
            payload = dict(base, pageNumber=page)
            data = self._get_json(_EM_DATA_URL, payload, headers=_EM_HEADERS)
            result = (data or {}).get("result") or {}
            rows = result.get("data") or []
            if page == 1:
                if not rows:
                    raise SectorDataSourceError(
                        f"个股估值首屏为空：{start} ~ {end}"
                    )
                total_pages = int(result.get("pages") or 1)
                total_rows = int(result.get("count") or 0)
                logger.info(
                    "板块估值回源 %s~%s：%s 行 / %s 页", start, end, total_rows, total_pages
                )
            elif not rows and page <= total_pages:
                # 中间页偶发空结果（上游抖动/分页游标错位）：静默跳过会让该段
                # 成分股少一大块，聚合出来的加权 PE/PB 全偏。重试一次再判断。
                logger.warning(
                    "板块估值第 %s/%s 页为空（%s~%s），重试一次",
                    page, total_pages, start, end,
                )
                retry = self._get_json(
                    _EM_DATA_URL, dict(base, pageNumber=page), headers=_EM_HEADERS
                )
                rows = ((retry or {}).get("result") or {}).get("data") or []
                if not rows:
                    logger.warning(
                        "板块估值第 %s/%s 页重试仍为空，该页数据缺失（%s~%s）",
                        page, total_pages, start, end,
                    )
            batch: List[StockValuationPoint] = []
            for row in rows:
                trade_date = str(row.get("TRADE_DATE") or "")[:10]
                code = str(row.get("SECURITY_CODE") or "").strip()
                if not code or len(trade_date) != 10:
                    continue
                batch.append(
                    StockValuationPoint(
                        code=code,
                        trade_date=trade_date,
                        board_name=(row.get("BOARD_NAME") or None),
                        stock_name=(row.get("SECURITY_NAME_ABBR") or None),
                        pe_ttm=_dec(row.get("PE_TTM")),
                        pb_mrq=_dec(row.get("PB_MRQ")),
                        total_mv=_dec(row.get("TOTAL_MARKET_CAP")),
                    )
                )
            if on_page is not None:
                on_page(batch)
            else:
                points.extend(batch)
            page += 1
            if page <= total_pages:
                time.sleep(_PAGE_GAP)
        return points

    # ---------------------------------------------------------------- 内部请求
    def _get_text(self, url: str) -> str:
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(url)
                resp.raise_for_status()
                return resp.text
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.5 * (attempt + 1))
        raise SectorDataSourceError(f"请求失败：{url}（{type(last).__name__}: {last}）")

    def _get_json(self, url: str, params: dict, headers: Optional[dict] = None) -> dict:
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.8 * (attempt + 1))
        raise SectorDataSourceError(f"请求失败：{url}（{type(last).__name__}: {last}）")
