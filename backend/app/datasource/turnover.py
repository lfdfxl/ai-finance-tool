"""同花顺日线数据源（带成交量与成交额的备用源）。

用途: 为「大盘量能」图提供 1–5 年的逐日成交量/成交额，并支持个股叠加。
模块: datasource.turnover
作者: WorkBuddy
创建/更新时间: 2026-11-27

为什么需要这个源（实测 2026-11-27）:
    东财 ``push2his/push2/2.push2his`` 的 ``/api/qt/stock/kline/get`` 三个域名
    全部 ``RemoteProtocolError``（路径级丢弃，且成段持续）；网易历史 CSV 返回 502；
    腾讯 ``fqkline`` 可用但**没有成交额**。同花顺的年度文件接口 meanwhile
    同时带成交量与成交额，是当前唯一能拿到 5 年成交额历史的源。

接口口径（实测 2026-11-27）:
    ``http://d.10jqka.com.cn/v6/line/{code}/01/{year}.js`` 返回一段 JSONP，
    ``"data":"日期,开,高,低,收,成交量,成交额,涨跌幅,..."``，分号分隔。
    注意字段顺序是 **开,高,低,收**（不是开收高低），收盘在第 5 列。
    成交量单位是**股**（东财是手，入库前统一 ×100 归一为股）。

代码映射:
    - 上证指数 1A0001 是历史遗留代码，前缀必须写 ``hs_1A0001``；
    - 其它指数直接用 ``hs_<六位代码>``（如深证综指 hs_399106）；
    - 个股 ``hs_<六位代码>``（600519 → hs_600519，000001 → hs_000001 平安银行）。

合规: 公开网页接口、无需登录，非官方承诺的开放 API；调用频率需克制（一年一次请求）。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence

import httpx

logger = logging.getLogger(__name__)

_HOST = "http://d.10jqka.com.cn"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "http://stockpage.10jqka.com.cn/",
}
_DATA_RE = re.compile(r'"data":"([^"]*)"')
#: 允许拼进上游路径的代码字符：字母数字，4–12 位
_SAFE_CODE = re.compile(r"[A-Za-z0-9]{4,12}")

#: 上证指数在同花顺的历史代码
_SH_INDEX_ALIAS = {"SH000001": "hs_1A0001"}

#: 两次请求之间的间隔（秒）：同花顺对高频访问敏感，全年 5 个文件足够慢
_REQUEST_GAP = 0.25


class TurnoverDataSourceError(Exception):
    """上游不可达或返回结构不符。"""


@dataclass(frozen=True)
class OhlcvRow:
    """一行日线。volume 单位为股，amount 单位为元（可能为空）。"""

    trade_date: str
    open: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    close: Optional[Decimal]
    volume: Optional[Decimal]
    amount: Optional[Decimal]


def _dec(value: object) -> Optional[Decimal]:
    if value is None or value == "" or value == "-":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def ths_code(kind: str, code: str) -> str:
    """把内部代码转成同花顺的路径代码。

    Args:
        kind: ``INDEX`` / ``STOCK`` / ``SECTOR``。
        code: 指数如 ``SH000001`` / ``SZ399106``；个股如 ``600519``；
            板块为同花顺行业代码，如 ``881121``。

    Note:
        板块指数走 ``bk_881121`` 前缀。行业代码本身以 88 开头，
        与 ``hs_`` 前缀的指数/个股不冲突。

    Raises:
        TurnoverDataSourceError: 代码含非法字符（会破坏上游 URL 路径）。
    """
    # 纵深防御：代码最终会被拼进上游路径，只放行字母数字，
    # 避免 ``../`` 之类的输入穿透路径。调用方仍应先做白名单/格式校验。
    if not _SAFE_CODE.fullmatch(code or ""):
        raise TurnoverDataSourceError(f"代码含非法字符：{code!r}")
    if kind == "SECTOR":
        return "bk_" + code
    if kind == "INDEX":
        alias = _SH_INDEX_ALIAS.get(code)
        if alias:
            return alias
        return "hs_" + code[2:] if len(code) > 2 else "hs_" + code
    return "hs_" + code


class TurnoverDataProvider:
    """按年取同花顺日线（带成交量/成交额）。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 单年重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
    """

    name = "10jqka:line"
    license_note = "同花顺公开网页接口；非官方承诺的开放 API，请控制调用频率。"

    def __init__(
        self,
        timeout: float = 10.0,
        max_retries: int = 1,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self._owns_client = client is None
        self._client: Optional[httpx.Client] = client

    @property
    def client(self) -> httpx.Client:
        """按需创建客户端（httpx.Client 构造在本机约 4 秒，不能在容器里提前建）。"""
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

    def fetch_year(self, kind: str, code: str, year: int) -> List[OhlcvRow]:
        """取某个自然年的全部日线，按日期升序。

        Args:
            kind: ``INDEX`` / ``STOCK``。
            code: 内部代码。
            year: 年份。

        Raises:
            TurnoverDataSourceError: 上游不可达或没有有效行。
        """
        path = f"/v6/line/{ths_code(kind, code)}/01/{year}.js"
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(_HOST + path)
                resp.raise_for_status()
                text = resp.text
                break
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))
        else:
            raise TurnoverDataSourceError(
                f"请求失败：{path}（{type(last).__name__}: {last}）"
            )

        match = _DATA_RE.search(text)
        if not match:
            raise TurnoverDataSourceError(f"返回里没有 data 字段：{path}")

        rows: List[OhlcvRow] = []
        for line in match.group(1).split(";"):
            parts = line.strip().split(",")
            if len(parts) < 7:
                continue
            trade_date = parts[0].strip()
            if len(trade_date) != 8 or not trade_date.isdigit():
                continue
            volume = _dec(parts[5])
            amount = _dec(parts[6])
            # 当日未收盘时，同花顺会先放一行「成交量 0、成交额空」的占位。
            # 0 不能当真实值写库（实测 2026-11-27 上证就是这样被清零的），
            # 这里归一成 None：仓储层 upsert 时空值不覆盖旧值，
            # 当日量能再由快照接口在展示层补。
            if volume is not None and volume == 0:
                volume = None
            rows.append(
                OhlcvRow(
                    trade_date=f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}",
                    open=_dec(parts[1]),
                    high=_dec(parts[2]),
                    low=_dec(parts[3]),
                    close=_dec(parts[4]),
                    volume=volume,
                    amount=amount,
                )
            )
        if not rows:
            raise TurnoverDataSourceError(f"没有有效日线：{path}")
        rows.sort(key=lambda r: r.trade_date)
        return rows

    def fetch_years(self, kind: str, code: str, years: Sequence[int]) -> List[OhlcvRow]:
        """取多个年份并合并去重（同一年重复调用是幂等的）。

        Args:
            kind: ``INDEX`` / ``STOCK``。
            code: 内部代码。
            years: 年份列表，内部会排序去重。
        """
        merged: Dict[str, OhlcvRow] = {}
        for index, year in enumerate(sorted(set(years))):
            if index > 0:
                time.sleep(_REQUEST_GAP)
            try:
                for row in self.fetch_year(kind, code, year):
                    merged[row.trade_date] = row
            except TurnoverDataSourceError as exc:
                # 某一年的文件缺失（如上市前年份）不应让整段失败
                logger.warning("同花顺 %s 年数据不可用 code=%s err=%s", year, code, exc)
        if not merged:
            raise TurnoverDataSourceError(f"{code} 在 {list(years)} 年内没有任何日线")
        return [merged[d] for d in sorted(merged)]
