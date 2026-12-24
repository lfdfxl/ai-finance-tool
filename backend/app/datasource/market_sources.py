"""大盘行情多源适配器与负载均衡池。

用途: 为「大盘数据」提供东财 / 腾讯 / 新浪三家独立数据源，按轮询分摊请求，
      单源报错后自动切换并进入冷却，防止高频打同一家被限流或封禁。
模块: datasource.market_sources
作者: WorkBuddy
创建/更新时间: 2026-12-24

背景（阿里云实测 2026-12-24）:
    服务器 IP 上 ``push2.eastmoney.com`` / ``push2his.eastmoney.com`` 全系域名
    被 ``Server disconnected without sending a response`` 掐断，导致
    ``/api/v1/market/overview`` 连续 503；同时刻腾讯 ``qt.gtimg.cn`` /
    ``web.ifzq.gtimg.cn`` 与新浪 ``hq.sinajs.cn`` / ``quotes.sina.cn`` 均 200，
    且覆盖全部 7 个主要指数（含北证50）的分时与日/周/月 K 线。
    因此不能把东财写成唯一入口，也不能只做「东财挂了用腾讯」的固定主备：
    长期只打腾讯同样会触发限流。这里采用「轮询 + 失败冷却 + 自动回切」。

合规: 均为公开网页行情接口、无需登录，非官方承诺的开放 API。
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

import httpx

logger = logging.getLogger(__name__)

#: 三家独立数据源
VENDORS: Tuple[str, ...] = ("eastmoney", "tencent", "sina")

#: 供应商失败后的冷却基数（秒）；连续失败指数退避
_COOLDOWN_BASE = 120.0
_COOLDOWN_MAX = 600.0
#: 触发 429（限流）时直接长冷却，避免继续撞墙
_COOLDOWN_RATE_LIMIT = 600.0

#: 东财快照 / 分时支持多编号主机，分散单主机被丢包的概率
_EM_QUOTE_HOSTS: Tuple[str, ...] = (
    "https://push2.eastmoney.com",
    "https://1.push2.eastmoney.com",
    "https://2.push2.eastmoney.com",
    "https://3.push2.eastmoney.com",
    "https://4.push2.eastmoney.com",
    "https://7.push2.eastmoney.com",
    "https://8.push2.eastmoney.com",
)
#: 东财 K 线主机（与 eastmoney.py 保持一致）
_EM_KLINE_HOSTS: Tuple[str, ...] = (
    "https://push2his.eastmoney.com",
    "https://1.push2his.eastmoney.com",
    "https://2.push2his.eastmoney.com",
    "https://3.push2his.eastmoney.com",
    "https://4.push2his.eastmoney.com",
    "https://5.push2his.eastmoney.com",
    "https://6.push2his.eastmoney.com",
    "https://8.push2his.eastmoney.com",
)
_EM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://quote.eastmoney.com/",
}
_SINA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://finance.sina.com.cn",
}
_TX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://gu.qq.com/",
}
#: 东财 K 线周期参数
_EM_KLT = {"day": "101", "week": "102", "month": "103"}

_T = TypeVar("_T")


class MarketDataSourceError(Exception):
    """上游不可达、返回为空或结构不符。"""


def _dec(value: Any) -> Optional[Decimal]:
    """把上游的数值/字符串/"-" 统一转 Decimal。"""
    if value is None or value == "" or value == "-":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


@dataclass(frozen=True)
class IndexQuote:
    """一个指数的当日快照。金额单位：元；成交量单位：手。"""

    code: str
    name: str
    price: Optional[Decimal]
    change: Optional[Decimal]
    change_pct: Optional[Decimal]
    open: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    pre_close: Optional[Decimal]
    volume: Optional[Decimal]
    amount: Optional[Decimal]


@dataclass(frozen=True)
class IntradayPoint:
    """分时图上的一个点。time 形如 ``09:30``。"""

    time: str
    price: Decimal
    avg_price: Optional[Decimal]
    volume: Optional[Decimal]
    amount: Optional[Decimal]


@dataclass(frozen=True)
class DailyBar:
    """一根指数 K 线（日/周/月通用）。"""

    trade_date: str
    open: Optional[Decimal]
    close: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    volume: Optional[Decimal]
    amount: Optional[Decimal]


class _RateLimited(MarketDataSourceError):
    """上游明确限流（HTTP 429），需要更长冷却。"""


class _HttpMixin:
    """共用的 HTTP 读取与解码。"""

    timeout: float
    max_retries: int
    client: httpx.Client
    direct_client: httpx.Client

    def _request(
        self,
        url: str,
        params: Dict[str, str],
        *,
        direct: bool = False,
        encoding: str = "utf-8",
        headers: Optional[Dict[str, str]] = None,
        retries: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> str:
        client = self.direct_client if direct else self.client
        attempts = self.max_retries if retries is None else retries
        last: Optional[Exception] = None
        for attempt in range(attempts + 1):
            try:
                resp = client.get(
                    url, params=params, headers=headers, timeout=timeout or self.timeout
                )
                if resp.status_code == 429:
                    raise _RateLimited(f"上游限流 429：{url}")
                resp.raise_for_status()
                return resp.content.decode(encoding, errors="replace")
            except _RateLimited:
                raise
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < attempts:
                    time.sleep(0.3 * (attempt + 1))
        mode = "直连" if direct else "代理/默认"
        raise MarketDataSourceError(
            f"请求失败（{mode}）：{url}（{type(last).__name__}: {last}）"
        )

    def _get_json(
        self,
        url: str,
        params: Dict[str, str],
        *,
        direct: bool = False,
        headers: Optional[Dict[str, str]] = None,
        retries: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        text = self._request(
            url, params, direct=direct, headers=headers, retries=retries, timeout=timeout
        )
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise MarketDataSourceError(f"上游返回非 JSON：{url}") from exc
        if not isinstance(obj, dict):
            raise MarketDataSourceError(f"上游 JSON 结构不符：{url}")
        return obj


# --------------------------------------------------------------------------- 东财
class _EastmoneySource(_HttpMixin):
    """东财多主机适配器。单主机故障立即换下一个，失败时再试一次直连。"""

    name = "eastmoney"

    def __init__(self, provider: Any) -> None:
        self._p = provider
        self._host_cursor = random.randrange(len(_EM_QUOTE_HOSTS))

    @property
    def timeout(self) -> float:  # type: ignore[override]
        return self._p.timeout

    @property
    def max_retries(self) -> int:  # type: ignore[override]
        return 0

    @property
    def client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.client

    @property
    def direct_client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.direct_client

    def _em_get(
        self, path: str, params: Dict[str, str], hosts: Sequence[str], max_hosts: int
    ) -> Dict[str, Any]:
        errors: List[str] = []
        n = len(hosts)
        start = self._host_cursor % n
        # 单主机探测超时压短：坏节点通常是立即断连或短超时，不能让 8 个候选
        # 叠成几十秒空等；逐个轮询确保「某个编号节点可用」时一定能命中。
        probe_timeout = min(self._p.timeout, 4.0)
        for off in range(min(n, max_hosts)):
            idx = (start + off) % n
            host = hosts[idx]
            try:
                payload = self._get_json(
                    host + path,
                    params,
                    direct=False,
                    headers=_EM_HEADERS,
                    retries=0,
                    timeout=probe_timeout,
                )
                self._host_cursor = (idx + 1) % n
                return payload
            except _RateLimited:
                raise
            except MarketDataSourceError as exc:
                errors.append(str(exc))
        # 直连兜底只试 1 个主机：企业代理与直连二选一，不把超时放大 N 倍
        host = hosts[start]
        try:
            payload = self._get_json(
                host + path,
                params,
                direct=True,
                headers=_EM_HEADERS,
                retries=0,
                timeout=probe_timeout,
            )
            self._host_cursor = (start + 1) % n
            return payload
        except MarketDataSourceError as exc:
            errors.append(str(exc))
        raise MarketDataSourceError("东财候选主机均不可用：" + " | ".join(errors[-2:]))

    def fetch_quotes(
        self, codes: Sequence[str], index_meta: Dict[str, Dict[str, str]]
    ) -> List[IndexQuote]:
        secids = ",".join(index_meta[c]["secid"] for c in codes)
        payload = self._em_get(
            "/api/qt/ulist.np/get",
            {
                "fltt": "2",
                "invt": "2",
                "secids": secids,
                "fields": "f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18",
            },
            _EM_QUOTE_HOSTS,
            max_hosts=len(_EM_QUOTE_HOSTS),
        )
        rows = (payload.get("data") or {}).get("diff") or []
        if not rows:
            raise MarketDataSourceError("快照接口返回为空")
        by_secid = {str(r.get("f13")) + "." + str(r.get("f12")): r for r in rows}
        result: List[IndexQuote] = []
        for code in codes:
            row = by_secid.get(index_meta[code]["secid"])
            if row is None:
                continue
            result.append(
                IndexQuote(
                    code=code,
                    name=str(row.get("f14") or index_meta[code]["name"]),
                    price=_dec(row.get("f2")),
                    change=_dec(row.get("f4")),
                    change_pct=_dec(row.get("f3")),
                    open=_dec(row.get("f17")),
                    high=_dec(row.get("f15")),
                    low=_dec(row.get("f16")),
                    pre_close=_dec(row.get("f18")),
                    volume=_dec(row.get("f5")),
                    amount=_dec(row.get("f6")),
                )
            )
        if not result:
            raise MarketDataSourceError("快照接口未返回任何目标指数")
        return result

    def fetch_intraday(
        self, code: str, meta: Dict[str, str]
    ) -> Tuple[str, Optional[Decimal], List[IntradayPoint]]:
        payload = self._em_get(
            "/api/qt/stock/trends2/get",
            {
                "secid": meta["secid"],
                "fields1": "f1,f2,f3,f4,f5,f6,f7,f8",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "iscr": "0",
                "ndays": "1",
            },
            _EM_QUOTE_HOSTS,
            max_hosts=len(_EM_QUOTE_HOSTS),
        )
        data = payload.get("data") or {}
        raw = data.get("trends") or []
        if not raw:
            raise MarketDataSourceError("分时接口返回为空")
        points: List[IntradayPoint] = []
        trade_date = ""
        for line in raw:
            parts = str(line).split(",")
            if len(parts) < 3:
                continue
            stamp = parts[0].strip()
            if not trade_date and " " in stamp:
                trade_date = stamp.split(" ", 1)[0]
            price = _dec(parts[2])
            if price is None:
                continue
            points.append(
                IntradayPoint(
                    time=stamp.split(" ", 1)[1] if " " in stamp else stamp,
                    price=price,
                    avg_price=_dec(parts[7]) if len(parts) > 7 else None,
                    volume=_dec(parts[5]) if len(parts) > 5 else None,
                    amount=_dec(parts[6]) if len(parts) > 6 else None,
                )
            )
        if not points:
            raise MarketDataSourceError("分时接口未返回有效点位")
        return trade_date, _dec(data.get("preClose")), points

    def fetch_bars(
        self,
        code: str,
        meta: Dict[str, str],
        period: str,
        limit: int,
        *,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> List[DailyBar]:
        params: Dict[str, str] = {
            "secid": meta["secid"],
            "klt": _EM_KLT[period],
            "fqt": "0",
            "lmt": str(limit),
            "end": end.replace("-", "") if end else "20500101",
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57",
        }
        if start:
            params["beg"] = start.replace("-", "")
        payload = self._em_get(
            "/api/qt/stock/kline/get", params,
            _EM_KLINE_HOSTS,
            max_hosts=len(_EM_KLINE_HOSTS),
        )
        rows = (payload.get("data") or {}).get("klines") or []
        bars: List[DailyBar] = []
        for line in rows:
            parts = str(line).split(",")
            if len(parts) < 3:
                continue
            bars.append(
                DailyBar(
                    trade_date=parts[0].strip(),
                    open=_dec(parts[1]),
                    close=_dec(parts[2]),
                    high=_dec(parts[3]) if len(parts) > 3 else None,
                    low=_dec(parts[4]) if len(parts) > 4 else None,
                    volume=_dec(parts[5]) if len(parts) > 5 else None,
                    amount=_dec(parts[6]) if len(parts) > 6 else None,
                )
            )
        if not bars:
            raise MarketDataSourceError("东财 K 线返回为空")
        return bars


# --------------------------------------------------------------------------- 腾讯
_TX_QUOTE_URL = "https://qt.gtimg.cn/q="
_TX_MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
_TX_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_TX_VAR_RE = re.compile(r'^v_([a-z0-9]+)="(.*)";?$')


def _tx_code(secid: str, code: str = "") -> str:
    """内部代码 → 腾讯/新浪代码。

    东财把北证50 也记作 ``0.899050``，不能只按 secid 市场位推断，
    否则北证会被误拼成 ``sz899050``。
    """
    _, num = secid.split(".", 1)
    if code.startswith("BJ") or num.startswith("899"):
        return "bj" + num
    market = secid.split(".", 1)[0]
    return ("sh" if market == "1" else "sz") + num


class _TencentSource(_HttpMixin):
    """腾讯行情适配器：快照 / 分时 / 日周月 K 线全覆盖。"""

    name = "tencent"

    def __init__(self, provider: Any) -> None:
        self._p = provider

    @property
    def timeout(self) -> float:  # type: ignore[override]
        return self._p.timeout

    @property
    def max_retries(self) -> int:  # type: ignore[override]
        return 0

    @property
    def client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.client

    @property
    def direct_client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.direct_client

    def _get_tx(self, url: str, params: Dict[str, str]) -> Dict[str, Any]:
        try:
            return self._get_json(url, params, headers=_TX_HEADERS, retries=0)
        except MarketDataSourceError:
            return self._get_json(url, params, direct=True, headers=_TX_HEADERS, retries=0)

    def _get_tx_text(self, url: str, params: Dict[str, str]) -> str:
        try:
            return self._request(url, params, encoding="gbk", headers=_TX_HEADERS, retries=0)
        except MarketDataSourceError:
            return self._request(
                url, params, direct=True, encoding="gbk", headers=_TX_HEADERS, retries=0
            )

    def fetch_quotes(
        self, codes: Sequence[str], index_meta: Dict[str, Dict[str, str]]
    ) -> List[IndexQuote]:
        tx_to_code = {_tx_code(index_meta[c]["secid"], c): c for c in codes}
        text = self._get_tx_text(_TX_QUOTE_URL + ",".join(tx_to_code), {})
        found: Dict[str, IndexQuote] = {}
        for line in text.splitlines():
            m = _TX_VAR_RE.match(line.strip())
            if not m:
                continue
            tx, body = m.group(1), m.group(2)
            code = tx_to_code.get(tx)
            if not code:
                continue
            p = body.split("~")
            if len(p) < 38:
                continue
            # 字段 37 为成交额（万元），统一折算成元；36 为成交量（手）
            amount_wan = _dec(p[37])
            found[code] = IndexQuote(
                code=code,
                name=p[1] or index_meta[code]["name"],
                price=_dec(p[3]),
                change=_dec(p[31]),
                change_pct=_dec(p[32]),
                open=_dec(p[5]),
                high=_dec(p[33]),
                low=_dec(p[34]),
                pre_close=_dec(p[4]),
                volume=_dec(p[36]),
                amount=amount_wan * Decimal("10000") if amount_wan is not None else None,
            )
        if not found:
            raise MarketDataSourceError("腾讯快照未返回目标指数")
        return [found[c] for c in codes if c in found]

    def fetch_intraday(
        self, code: str, meta: Dict[str, str]
    ) -> Tuple[str, Optional[Decimal], List[IntradayPoint]]:
        tx = _tx_code(meta["secid"], code)
        payload = self._get_tx(_TX_MINUTE_URL, {"code": tx})
        node = ((payload.get("data") or {}).get(tx) or {})
        block = node.get("data") or {}
        raw = block.get("data") or []
        if not raw:
            raise MarketDataSourceError("腾讯分时返回为空")
        raw_date = str(block.get("date") or "")
        trade_date = (
            f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
            if len(raw_date) == 8
            else ""
        )
        # 分时行：HHMM 价格 累计成交量(手) 累计成交额(元)
        points: List[IntradayPoint] = []
        prev_vol: Optional[Decimal] = None
        prev_amt: Optional[Decimal] = None
        for line in raw:
            parts = str(line).split()
            if len(parts) < 4:
                continue
            price = _dec(parts[1])
            cum_vol = _dec(parts[2])
            cum_amt = _dec(parts[3])
            if price is None:
                continue
            vol = cum_vol - prev_vol if (cum_vol is not None and prev_vol is not None) else None
            amt = cum_amt - prev_amt if (cum_amt is not None and prev_amt is not None) else None
            if vol is not None and vol < 0:
                vol = None
            if amt is not None and amt < 0:
                amt = None
            time_text = parts[0]
            points.append(
                IntradayPoint(
                    time=time_text[:2] + ":" + time_text[2:4] if len(time_text) == 4 else time_text,
                    price=price,
                    # 腾讯分时未给均价线；不臆造「成交额/成交量」换算值冒充东财均价
                    avg_price=None,
                    volume=vol,
                    amount=amt,
                )
            )
            prev_vol, prev_amt = cum_vol, cum_amt
        if not points:
            raise MarketDataSourceError("腾讯分时未返回有效点位")
        qt = (node.get("qt") or {}).get(tx) or []
        pre_close = _dec(qt[4]) if len(qt) > 4 else None
        return trade_date, pre_close, points

    #: 单次区间请求最多切 12 段（约 36 年），防止超长区间放大上游请求
    _MAX_SEGMENTS = 12

    @staticmethod
    def _range_segments(start: Optional[str], end: Optional[str]) -> List[Tuple[str, str]]:
        """把自定义区间切成 ≤3 年的段，绕开腾讯单次 count 截断（count 优先于 start）。

        只传 ``end`` 时不再从 2005 年起空打多段：回推 3 年窗口即可覆盖该 end，
        避免 5～6 次完全落在 end 之后的无效请求。
        """
        today = date.today()
        end_d = min(date.fromisoformat(end), today) if end else today
        if start:
            start_d = date.fromisoformat(start)
        else:
            start_d = date(max(2005, end_d.year - 2), 1, 1)
        if start_d > end_d:
            raise MarketDataSourceError("起始日期晚于结束日期")
        out: List[Tuple[str, str]] = []
        cur = start_d
        while cur <= end_d:
            seg_end = min(date(cur.year + 2, 12, 31), end_d)
            out.append((cur.isoformat(), seg_end.isoformat()))
            cur = date(seg_end.year + 1, 1, 1)
        if len(out) > _TencentSource._MAX_SEGMENTS:
            raise MarketDataSourceError("请求区间跨度过长，请缩短起止日期")
        return out

    def fetch_bars(
        self,
        code: str,
        meta: Dict[str, str],
        period: str,
        limit: int,
        *,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> List[DailyBar]:
        tx = _tx_code(meta["secid"], code)
        if not (start or end):
            requests = [("", "", limit)]
        else:
            seg_count = {"day": 820, "week": 170, "month": 40}.get(period, 820)
            requests = [(s, e, seg_count) for s, e in self._range_segments(start, end)]

        by_date: Dict[str, DailyBar] = {}
        for seg_start, seg_end, count in requests:
            param = f"{tx},{period},{seg_start},{seg_end},{count},"
            payload = self._get_tx(_TX_KLINE_URL, {"param": param})
            node = ((payload.get("data") or {}).get(tx) or {})
            rows = node.get(period) or node.get("qfq" + period) or []
            if not rows:
                # 前导空段常见于指数上市前（如创业板指 2005~2009），属合法；
                # 已有数据之后又空则返回缺段，属上游异常，须抛错切源而非静默跳过。
                if by_date:
                    raise MarketDataSourceError(
                        f"腾讯 K 线分段返回为空：{seg_start} ~ {seg_end}"
                    )
                continue
            for row in rows:
                parts = list(row) if isinstance(row, (list, tuple)) else str(row).split(",")
                if len(parts) < 6:
                    continue
                day = str(parts[0]).strip()
                by_date[day] = DailyBar(
                    trade_date=day,
                    open=_dec(parts[1]),
                    close=_dec(parts[2]),
                    high=_dec(parts[3]),
                    low=_dec(parts[4]),
                    volume=_dec(parts[5]),
                    amount=None,
                )
        bars = [by_date[d] for d in sorted(by_date)]
        if not bars:
            raise MarketDataSourceError("腾讯 K 线返回为空")
        return bars if (start or end) else bars[-limit:]


# --------------------------------------------------------------------------- 新浪
_SINA_QUOTE_URL = "https://hq.sinajs.cn/list="
_SINA_KLINE_URL = "https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_data=/CN_MarketDataService.getKLineData"
_SINA_VAR_RE = re.compile(r'^var hq_str_([a-z0-9]+)="(.*)";?$')


class _SinaSource(_HttpMixin):
    """新浪行情适配器：完整快照 + 1 分钟分时 + 240 分钟日线（周/月由日线聚合）。"""

    name = "sina"
    #: 实测 ``CN_MarketDataService.getKLineData`` 即使请求 datalen=1023 也只返回
    #: 最近 400 根日线（约 1.6 年）；按 1023 估算深度会导致大量区间请求白打新浪再切源。
    _MAX_DEPTH = 400

    def __init__(self, provider: Any) -> None:
        self._p = provider

    @property
    def timeout(self) -> float:  # type: ignore[override]
        return self._p.timeout

    @property
    def max_retries(self) -> int:  # type: ignore[override]
        return 0

    @property
    def client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.client

    @property
    def direct_client(self) -> httpx.Client:  # type: ignore[override]
        return self._p.direct_client

    def _get_sina_text(self, url: str, params: Dict[str, str]) -> str:
        try:
            return self._request(
                url, params, encoding="gbk", headers=_SINA_HEADERS, retries=0
            )
        except MarketDataSourceError:
            return self._request(
                url, params, direct=True, encoding="gbk", headers=_SINA_HEADERS, retries=0
            )

    def _get_sina_jsonp(self, symbol: str, scale: int, datalen: int) -> List[Dict[str, Any]]:
        text = self._get_sina_text(
            _SINA_KLINE_URL,
            {
                "symbol": symbol,
                "scale": str(scale),
                "ma": "no",
                "datalen": str(datalen),
            },
        )
        start, end = text.find("("), text.rfind(")")
        if start < 0 or end <= start:
            raise MarketDataSourceError("新浪 JSONP 结构不符")
        try:
            rows = json.loads(text[start + 1 : end])
        except ValueError as exc:
            raise MarketDataSourceError("新浪 JSONP 内容无法解析") from exc
        if not isinstance(rows, list) or not rows:
            raise MarketDataSourceError("新浪 K 线返回为空")
        return rows

    def fetch_quotes(
        self, codes: Sequence[str], index_meta: Dict[str, Dict[str, str]]
    ) -> List[IndexQuote]:
        sina_to_code = {_tx_code(index_meta[c]["secid"], c): c for c in codes}
        text = self._get_sina_text(_SINA_QUOTE_URL + ",".join(sina_to_code), {})
        found: Dict[str, IndexQuote] = {}
        for line in text.splitlines():
            m = _SINA_VAR_RE.match(line.strip())
            if not m:
                continue
            code = sina_to_code.get(m.group(1))
            if not code:
                continue
            p = m.group(2).split(",")
            if len(p) < 10:
                continue
            price, pre_close = _dec(p[3]), _dec(p[2])
            change = price - pre_close if (price is not None and pre_close) else None
            pct = change / pre_close * Decimal("100") if (change is not None and pre_close) else None
            found[code] = IndexQuote(
                code=code,
                name=p[0] or index_meta[code]["name"],
                price=price,
                change=change,
                change_pct=pct,
                open=_dec(p[1]),
                high=_dec(p[4]),
                low=_dec(p[5]),
                pre_close=pre_close,
                volume=_dec(p[8]),
                amount=_dec(p[9]),
            )
        if not found:
            raise MarketDataSourceError("新浪快照未返回目标指数")
        return [found[c] for c in codes if c in found]

    def fetch_intraday(
        self, code: str, meta: Dict[str, str]
    ) -> Tuple[str, Optional[Decimal], List[IntradayPoint]]:
        symbol = _tx_code(meta["secid"], code)
        rows = self._get_sina_jsonp(symbol, scale=1, datalen=241)
        # datalen=241 是「最近 241 分钟」，跨交易日时前半段属于上一交易日，
        # 只保留最新一个交易日的点，否则分时图会带上昨天尾盘。
        dates = sorted({str(r.get("day") or "")[:10] for r in rows if r.get("day")})
        trade_date = dates[-1] if dates else ""
        rows = [r for r in rows if str(r.get("day") or "").startswith(trade_date)]
        points: List[IntradayPoint] = []
        for row in rows:
            stamp = str(row.get("day") or "")
            close = _dec(row.get("close"))
            if close is None:
                continue
            # 新浪 volume 单位为股，换算成手；amount 为元
            vol = _dec(row.get("volume"))
            amt = _dec(row.get("amount"))
            vol_lot = vol / Decimal("100") if vol is not None else None
            time_text = stamp.split(" ", 1)[1][:5] if " " in stamp else stamp[:5]
            points.append(
                IntradayPoint(
                    time=time_text,
                    price=close,
                    avg_price=None,
                    volume=vol_lot,
                    amount=amt,
                )
            )
        if not points:
            raise MarketDataSourceError("新浪分时未返回有效点位")
        return trade_date, None, points

    @staticmethod
    def _aggregate(bars: List[DailyBar], period: str, limit: int) -> List[DailyBar]:
        """把日线聚合成周线/月线：开取首日、高低取极值、收取末日、量求和。"""
        groups: Dict[str, List[DailyBar]] = defaultdict(list)
        for bar in bars:
            try:
                d = date.fromisoformat(bar.trade_date)
            except ValueError:
                continue
            key = f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}" if period == "week" else bar.trade_date[:7]
            groups[key].append(bar)
        out: List[DailyBar] = []
        for items in groups.values():
            items.sort(key=lambda b: b.trade_date)
            opens = [b.open for b in items if b.open is not None]
            closes = [b.close for b in items if b.close is not None]
            highs = [b.high for b in items if b.high is not None]
            lows = [b.low for b in items if b.low is not None]
            vols = [b.volume for b in items if b.volume is not None]
            out.append(
                DailyBar(
                    trade_date=items[-1].trade_date,
                    open=opens[0] if opens else None,
                    close=closes[-1] if closes else None,
                    high=max(highs) if highs else None,
                    low=min(lows) if lows else None,
                    volume=sum(vols) if vols else None,
                    amount=None,
                )
            )
        return out[-limit:]

    def fetch_bars(
        self,
        code: str,
        meta: Dict[str, str],
        period: str,
        limit: int,
        *,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> List[DailyBar]:
        symbol = _tx_code(meta["secid"], code)
        cap = self._MAX_DEPTH
        datalen = limit
        if period == "week":
            datalen = min(cap, max(limit * 7, 250))
        elif period == "month":
            datalen = min(cap, max(limit * 31, 500))
        if start or end:
            # 新浪只支持「最近 N 根」，按起始日期估算需要回看多少根（实测上限 400）
            span_days = max(0, (date.today() - date.fromisoformat(start)).days) if start else 365
            if period == "day":
                datalen = min(cap, max(400, int(span_days * 0.75) + 30))
            elif period == "week":
                datalen = min(cap, max(250, int(span_days / 7) + 20))
            else:
                datalen = min(cap, max(120, int(span_days / 30) + 12))
        rows = self._get_sina_jsonp(symbol, scale=240, datalen=datalen)
        bars: List[DailyBar] = []
        for row in rows:
            close = _dec(row.get("close"))
            if close is None:
                continue
            vol = _dec(row.get("volume"))
            bars.append(
                DailyBar(
                    trade_date=str(row.get("day") or "")[:10],
                    open=_dec(row.get("open")),
                    close=close,
                    high=_dec(row.get("high")),
                    low=_dec(row.get("low")),
                    # 新浪 volume 为股，换算成手以与东财/腾讯一致
                    volume=vol / Decimal("100") if vol is not None else None,
                    amount=_dec(row.get("amount")),
                )
            )
        if not bars:
            raise MarketDataSourceError("新浪日线未返回有效数据")
        out = bars[-limit:] if period == "day" else self._aggregate(bars, period, limit)
        if start or end:
            # 必须同时校验起点和终点：只传过去某 end 时新浪只给最近 400 根，
            # 过滤后为空却按「空区间」返回会掩盖上游深度不足、阻断自动切源。
            out = [
                b for b in out
                if (not start or b.trade_date >= start) and (not end or b.trade_date <= end)
            ]
            tolerance = 20 if period == "day" else 45
            if not out:
                raise MarketDataSourceError("新浪历史深度不足以覆盖指定时间段")
            if start and date.fromisoformat(out[0].trade_date) > date.fromisoformat(start) + timedelta(days=tolerance):
                raise MarketDataSourceError("新浪历史深度不足以覆盖指定起始日期")
            if end and date.fromisoformat(end) <= date.today() and date.fromisoformat(out[-1].trade_date) < date.fromisoformat(end) - timedelta(days=tolerance):
                raise MarketDataSourceError("新浪历史深度不足以覆盖指定结束日期")
        return out


# --------------------------------------------------------------------------- 负载均衡池
class MarketSourcePool:
    """三家数据源的轮询 + 失败自动切换 + 冷却恢复。

    Args:
        provider: 持有 HTTP 客户端的 ``MarketDataProvider``。
        cooldown_base: 首次失败后的冷却秒数。
        cooldown_max: 冷却上限。
        vendors: 可注入的厂商名顺序（测试用）。
    """

    def __init__(
        self,
        provider: Any,
        *,
        cooldown_base: float = _COOLDOWN_BASE,
        cooldown_max: float = _COOLDOWN_MAX,
        vendors: Sequence[str] = VENDORS,
    ) -> None:
        self._provider = provider
        self.cooldown_base = cooldown_base
        self.cooldown_max = cooldown_max
        self.vendors: Tuple[str, ...] = tuple(vendors)
        builders: Dict[str, Callable[[Any], Any]] = {
            "eastmoney": _EastmoneySource,
            "tencent": _TencentSource,
            "sina": _SinaSource,
        }
        self.sources: Dict[str, Any] = {v: builders[v](provider) for v in self.vendors}
        # 随机起点：多实例部署时不会同时把请求打到同一家
        self._cursor = random.randrange(len(self.vendors))
        self._down_until: Dict[str, float] = {v: 0.0 for v in self.vendors}
        self._fails: Dict[str, int] = {v: 0 for v in self.vendors}
        #: 轮询游标 / 冷却表跨请求共享，需加锁保护读改写
        self._lock = threading.RLock()

    @property
    def warnings(self) -> List[str]:
        """本次请求的降级提示，由 provider 的 per-request scope 隔离。"""
        return self._provider.warnings

    def drain_warnings(self) -> List[str]:
        """取出并清空本次请求的降级提示。"""
        return self._provider.drain_warnings()

    def status(self) -> Dict[str, Dict[str, Any]]:
        """健康状态（供排查/日志）：冷却中、连续失败次数。"""
        now = time.time()
        with self._lock:
            return {
                v: {
                    "down": self._down_until[v] > now,
                    "cooldownSeconds": max(0, int(self._down_until[v] - now)),
                    "fails": self._fails[v],
                }
                for v in self.vendors
            }

    def call(self, capability: str, action: Callable[[str], _T]) -> Tuple[str, _T]:
        """按轮询顺序调用各厂商，返回 ``(成功厂商, 结果)``。

        失败即记入冷却并切换下一家；全冷却时仍按冷却到期先后探测一次，
        保证上游恢复后无需人工重启即可自动回切。
        """
        now = time.time()
        total = len(self.vendors)
        with self._lock:
            start = self._cursor % total
            order = [(start + off) % total for off in range(total)]
            healthy = [i for i in order if self._down_until[self.vendors[i]] <= now]
            probe = healthy or sorted(order, key=lambda i: self._down_until[self.vendors[i]])
        errors: List[str] = []
        for idx in probe:
            name = self.vendors[idx]
            try:
                # 网络请求在锁外执行，避免阻塞其它并发请求
                result = action(name)
            except MarketDataSourceError as exc:
                with self._lock:
                    self._fails[name] += 1
                    if isinstance(exc, _RateLimited):
                        cooldown = _COOLDOWN_RATE_LIMIT
                    else:
                        cooldown = min(
                            self.cooldown_base * (2 ** (self._fails[name] - 1)),
                            self.cooldown_max,
                        )
                    self._down_until[name] = time.time() + cooldown
                errors.append(f"{name}: {exc}")
                logger.warning(
                    "大盘数据源失败，切换下一个 capability=%s vendor=%s cooldown=%.0fs err=%s",
                    capability, name, cooldown, exc,
                )
                continue
            with self._lock:
                self._fails[name] = 0
                self._down_until[name] = 0.0
                self._cursor = (idx + 1) % total
            if idx != start and start in healthy:
                msg = f"{capability} 主数据源 {self.vendors[start]} 不可用，已自动切换至 {name}"
                logger.warning(msg)
                self.warnings.append(msg)
            return name, result
        with self._lock:
            self._cursor = (start + 1) % total
        raise MarketDataSourceError(
            f"{capability} 所有数据源均不可用 -> " + " | ".join(errors)
        )
