"""大盘指数行情数据源（东财公开行情接口）。

用途: 为「大盘数据」视图提供主要指数的当日快照、分时走势与近 N 日日线。
模块: datasource.market
作者: WorkBuddy
创建/更新时间: 2026-11-27

接口与实测口径（2026-11-27）:
    快照 ``push2.eastmoney.com/api/qt/ulist.np/get`` 一次可批量取多个指数，
    字段: f2 最新、f3 涨跌幅%、f4 涨跌额、f5 成交量(手)、f6 成交额(元)、
          f12 代码、f13 市场(1沪/0深)、f14 名称、f15 最高、f16 最低、
          f17 今开、f18 昨收。
    分时 ``push2.eastmoney.com/api/qt/stock/trends2/get`` 返回 ``data.trends``，
    每行逗号分隔: 日期 时间,开,收,高,低,成交量,成交额,均价；一个交易日 241 点。
    日线 ``push2his.eastmoney.com/api/qt/stock/kline/get``，每行:
    日期,开,收,高,低,成交量,成交额,...

    **push2his 主域会被上游路径级丢弃**（实测 2026-11-27：主域与 1.push2his
    均返回 Server disconnected，2.push2his 正常），因此沿用 index.py 的多域名
    轮询策略，不能只写一个域名。

合规: 公开网页接口、无需登录，非官方承诺的开放 API。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

logger = logging.getLogger(__name__)

#: 大盘视图展示的指数（顺序即前端卡片顺序）
INDEXES: Dict[str, Dict[str, str]] = {
    "SH000001": {"secid": "1.000001", "name": "上证指数"},
    "SZ399001": {"secid": "0.399001", "name": "深证成指"},
    "SZ399006": {"secid": "0.399006", "name": "创业板指"},
    "SH000688": {"secid": "1.000688", "name": "科创50"},
    "SH000300": {"secid": "1.000300", "name": "沪深300"},
    "SH000905": {"secid": "1.000905", "name": "中证500"},
    "BJ899050": {"secid": "0.899050", "name": "北证50"},
}

#: 未指定时默认展示的指数
DEFAULT_CODE = "SH000001"

_QUOTE_HOSTS = ("https://push2.eastmoney.com",)
_KLINE_HOSTS = (
    "https://push2his.eastmoney.com",
    "https://1.push2his.eastmoney.com",
    "https://2.push2his.eastmoney.com",
)
#: 日线备份源（腾讯）。东财 kline 被路径级丢弃时顶上：
#: 实测 2026-11-27 东财三个域名全部 RemoteProtocolError，腾讯正常。
#: 字段 [日期, 开, 收, 高, 低, 成交量(手)]，与东财同单位，但没有成交额。
_TX_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://quote.eastmoney.com/",
}

#: 进程内缓存时长（秒）。当日行情变化快，不做长缓存，也不落库 ——
#: 落库只对"以后还要回看"的历史序列有意义，当日快照没有这个价值。
_TTL_QUOTE = 20.0
_TTL_INTRADAY = 30.0
_TTL_DAILY = 600.0
#: 东财 kline 失败后的熔断时长（秒），期间直接用腾讯备份源
_KLINE_COOLDOWN = 300.0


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
    """一根指数日线。"""

    trade_date: str
    open: Optional[Decimal]
    close: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    volume: Optional[Decimal]
    amount: Optional[Decimal]


class MarketDataProvider:
    """取主要指数的大盘数据。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 每个域名的重试次数。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。

    Notes:
        客户端延迟到首次请求才创建：``httpx.Client()`` 的 SSL 上下文构建在本机
        约 4.1 秒，而测试每条用例都会新建 Container，提前创建会拖慢整个套件。
    """

    name = "eastmoney:market"
    license_note = "东方财富公开行情接口；非官方承诺的开放 API。"

    def __init__(
        self,
        timeout: float = 12.0,
        max_retries: int = 2,
        client: Optional[httpx.Client] = None,
        direct_client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self._owns_client = client is None
        self._owns_direct = direct_client is None
        self._client: Optional[httpx.Client] = client
        #: 直连客户端（trust_env=False）。仅用于 kline 的兜底重试：
        #: 实测 2026-11-27，系统代理能转发 push2 的快照/分时，但对 push2his
        #: 三个域名的 kline 请求全部直接断开（RemoteProtocolError），
        #: 而绕开代理直连 2.push2his 正常。企业代理环境反之，所以两种都试。
        #: 单测注入 MockTransport 时两个 client 可以指向同一替身。
        self._direct_client: Optional[httpx.Client] = direct_client
        self._quote_cache: Tuple[float, Dict[str, IndexQuote]] = (0.0, {})
        self._intraday_cache: Dict[str, Tuple[float, str, List[IntradayPoint]]] = {}
        self._daily_cache: Dict[str, Tuple[float, List[DailyBar]]] = {}
        #: 东财 kline 熔断截止时间。上游对这条路径的丢弃通常是成段的
        #: （实测一次 6 个组合全失败要花 8 秒），失败后先直接用腾讯，
        #: 免得每次刷新都让用户多等一轮。到期后重新探测。
        self._kline_down_until = 0.0

    # ------------------------------------------------------------------ 基础设施
    @property
    def client(self) -> httpx.Client:
        """按需创建 HTTP 客户端（理由见类文档）。"""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers=_HEADERS,
            )
        return self._client

    @property
    def direct_client(self) -> httpx.Client:
        """不走系统代理的客户端（理由见 ``__init__`` 的注释）。"""
        if self._direct_client is None:
            self._direct_client = httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers=_HEADERS,
                trust_env=False,
            )
        return self._direct_client

    def close(self) -> None:
        """释放自建客户端。"""
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None
        if self._direct_client is not None and self._owns_direct:
            self._direct_client.close()
            self._direct_client = None

    def available(self) -> bool:
        """数据源是否可用（供健康检查展示）。"""
        return True

    def _get_json(
        self, url: str, params: Dict[str, str], *, direct: bool = False
    ) -> Dict[str, Any]:
        """带重试的单次请求；失败抛 MarketDataSourceError。

        Args:
            url: 完整地址。
            params: 查询参数。
            direct: True 表示强制直连（忽略系统代理）。
        """
        last: Optional[Exception] = None
        client = self.direct_client if direct else self.client
        for attempt in range(self.max_retries + 1):
            try:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                return resp.json()
            except Exception as exc:  # noqa: BLE001 - 上游异常类型多样，统一包装
                last = exc
                if attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))
        mode = "直连" if direct else "代理/默认"
        raise MarketDataSourceError(
            f"请求失败（{mode}）：{url}（{type(last).__name__}: {last}）"
        )

    def _get_json_multi_host(
        self, hosts: Sequence[str], path: str, params: Dict[str, str]
    ) -> Dict[str, Any]:
        """先按域名轮询（默认网络配置），全失败后再直连轮询一次。

        两个维度都要覆盖：
        - **域名**：东财对 kline 这类路径存在"单域名被丢"的情况，写死一个域名
          会让功能在某个时段必然失败（实测主域与 1.push2his 被丢、2. 正常）；
        - **是否走代理**：系统代理能转发 push2 的快照/分时，却对 push2his 的
          kline 直接断开；而只能靠代理上网的环境反过来。两种都试，谁通用谁。
        """
        errors: List[str] = []
        for direct in (False, True):
            for host in hosts:
                try:
                    return self._get_json(host + path, params, direct=direct)
                except MarketDataSourceError as exc:
                    errors.append(str(exc))
                    logger.warning("大盘数据源回退：%s", exc)
        raise MarketDataSourceError("所有域名与网络模式均失败：" + " | ".join(errors[-2:]))

    # ------------------------------------------------------------------ 快照
    def fetch_quotes(
        self, codes: Optional[Sequence[str]] = None, *, force: bool = False
    ) -> List[IndexQuote]:
        """批量取指数当日快照，按 ``INDEXES`` 声明顺序返回。

        Args:
            codes: 需要的指数代码（如 ``["SH000001"]``）；None 表示全部。
            force: 忽略进程内缓存。
        """
        wanted = [c for c in (codes or list(INDEXES)) if c in INDEXES]
        if not wanted:
            raise MarketDataSourceError("未指定有效的指数代码")

        now = time.time()
        stamp, cached = self._quote_cache
        if not force and cached and now - stamp < _TTL_QUOTE:
            hit = [cached[c] for c in wanted if c in cached]
            if len(hit) == len(wanted):
                return hit

        secids = ",".join(INDEXES[c]["secid"] for c in wanted)
        payload = self._get_json(
            _QUOTE_HOSTS[0] + "/api/qt/ulist.np/get",
            {
                "fltt": "2",
                "invt": "2",
                "secids": secids,
                "fields": "f2,f3,f4,f5,f6,f12,f13,f14,f15,f16,f17,f18",
            },
        )
        data = payload.get("data") or {}
        rows = data.get("diff") or []
        if not rows:
            raise MarketDataSourceError("快照接口返回为空")

        # 上游返回顺序不保证与请求一致，按 secid 归一
        by_secid = {str(r.get("f13")) + "." + str(r.get("f12")): r for r in rows}
        result: List[IndexQuote] = []
        for code in wanted:
            row = by_secid.get(INDEXES[code]["secid"])
            if row is None:
                continue
            result.append(
                IndexQuote(
                    code=code,
                    name=str(row.get("f14") or INDEXES[code]["name"]),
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

        merged = dict(cached)
        merged.update({q.code: q for q in result})
        self._quote_cache = (now, merged)
        return result

    # ------------------------------------------------------------------ 分时
    def fetch_intraday(
        self, code: str, *, force: bool = False
    ) -> Tuple[str, Optional[Decimal], List[IntradayPoint]]:
        """取某指数当日分时。

        Returns:
            ``(交易日, 昨收, 点序列)``。交易日形如 ``2026-11-27``。
        """
        meta = INDEXES.get(code)
        if meta is None:
            raise MarketDataSourceError(f"不支持的指数代码：{code}")

        now = time.time()
        cached = self._intraday_cache.get(code)
        if not force and cached and now - cached[0] < _TTL_INTRADAY:
            return cached[1], cached[2], cached[3]

        payload = self._get_json(
            _QUOTE_HOSTS[0] + "/api/qt/stock/trends2/get",
            {
                "secid": meta["secid"],
                "fields1": "f1,f2,f3,f4,f5,f6,f7,f8",
                # f51 时间 f52 开 f53 收 f54 高 f55 低 f56 成交量 f57 成交额 f58 均价
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
                "iscr": "0",
                "ndays": "1",
            },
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

        pre_close = _dec(data.get("preClose"))
        self._intraday_cache[code] = (now, trade_date, pre_close, points)
        return trade_date, pre_close, points

    # ------------------------------------------------------------------ 日线
    def fetch_daily(
        self, code: str, limit: int = 60, *, force: bool = False
    ) -> List[DailyBar]:
        """取某指数最近 ``limit`` 根日线，按日期升序。"""
        meta = INDEXES.get(code)
        if meta is None:
            raise MarketDataSourceError(f"不支持的指数代码：{code}")
        limit = max(5, min(int(limit), 250))

        now = time.time()
        cached = self._daily_cache.get(code)
        if not force and cached and now - cached[0] < _TTL_DAILY and len(cached[1]) >= limit:
            return cached[1][-limit:]

        if time.time() < self._kline_down_until:
            # 熔断期内直接用备份源，省掉一轮注定失败的探测
            bars = self._daily_tencent(code, limit)
        else:
            try:
                bars = self._daily_eastmoney(meta, limit)
            except MarketDataSourceError as exc:
                # 东财 kline 会被路径级丢弃（实测 2026-11-27 三个域名全断），
                # 腾讯日线字段齐全且单位一致，用它顶上；都失败才降级。
                logger.warning("东财日线不可用，改用腾讯备份源 code=%s err=%s", code, exc)
                self._kline_down_until = time.time() + _KLINE_COOLDOWN
                bars = self._daily_tencent(code, limit)

        bars.sort(key=lambda b: b.trade_date)
        self._daily_cache[code] = (now, bars)
        return bars[-limit:]

    def _daily_eastmoney(self, meta: Dict[str, str], limit: int) -> List[DailyBar]:
        """东财 kline（含成交额）。"""
        payload = self._get_json_multi_host(
            _KLINE_HOSTS,
            "/api/qt/stock/kline/get",
            {
                "secid": meta["secid"],
                "klt": "101",
                "fqt": "0",
                "lmt": str(limit),
                "end": "20500101",
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
            },
        )
        data = payload.get("data") or {}
        rows = data.get("klines") or []
        if not rows:
            raise MarketDataSourceError("日线接口返回为空")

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
            raise MarketDataSourceError("日线接口未返回有效数据")
        return bars

    def _daily_tencent(self, code: str, limit: int) -> List[DailyBar]:
        """腾讯日线备份源。

        字段 ``[日期, 开, 收, 高, 低, 成交量(手)]``，与东财同单位，但没有成交额 ——
        所以日线图的副图统一用成交量，两个源都能画。
        """
        secid = INDEXES[code]["secid"]
        market, num = secid.split(".", 1)
        tx_code = ("sh" if market == "1" else "sz") + num
        params = {"param": f"{tx_code},day,,,{limit},"}

        try:
            payload = self._get_json(_TX_KLINE_URL, params)
        except MarketDataSourceError:
            payload = self._get_json(_TX_KLINE_URL, params, direct=True)

        node = (payload.get("data") or {}).get(tx_code) or {}
        rows = node.get("day") or node.get("qfqday") or []
        if not rows:
            raise MarketDataSourceError("腾讯日线返回为空")

        bars: List[DailyBar] = []
        for row in rows:
            parts = list(row) if isinstance(row, (list, tuple)) else str(row).split(",")
            if len(parts) < 6:
                continue
            bars.append(
                DailyBar(
                    trade_date=str(parts[0]).strip(),
                    open=_dec(parts[1]),
                    close=_dec(parts[2]),
                    high=_dec(parts[3]),
                    low=_dec(parts[4]),
                    volume=_dec(parts[5]),
                    amount=None,
                )
            )
        if not bars:
            raise MarketDataSourceError("腾讯日线未返回有效数据")
        return bars
