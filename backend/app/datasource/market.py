"""大盘指数行情数据源（轮询多源 + 自动切换 + 缓存）。

用途: 为「大盘数据」视图提供主要指数的当日快照、分时走势与日/周/月 K 线。
模块: datasource.market
作者: WorkBuddy
创建/更新时间: 2026-12-24

数据源与策略（详见 ``market_sources.py``）:
    东财 / 腾讯 / 新浪三家独立厂商，按轮询游标分摊请求，失败立即切下一家并
    进入指数退避冷却；冷却到期后自动半开探测恢复。东财内部再按多编号主机轮询，
    降低单 IP/单域名被封禁的风险。全部上游同时不可用时，若进程内仍有不超过
    宽限期的缓存，则展示缓存并显式告警，避免直接 503。

口径:
    快照 ``f2`` 最新、``f3`` 涨跌幅%、``f5`` 成交量(手)、``f6`` 成交额(元)、
    ``f17`` 今开、``f18`` 昨收；分时一个交易日约 241 点；
    K 线每行 ``日期,开,收,高,低,成交量,成交额``，周/月由上游直接给出或由日线聚合。

合规: 公开网页接口、无需登录，非官方承诺的开放 API。
"""

from __future__ import annotations

import logging
import threading
import time
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

from app.datasource.market_sources import (  # noqa: F401 - 对外沿用原导入路径
    DailyBar,
    IndexQuote,
    IntradayPoint,
    MarketDataSourceError,
    MarketSourcePool,
    VENDORS,
)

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

#: K 线周期（与前端周期切换一一对应）
KLINE_PERIODS = ("day", "week", "month")

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://quote.eastmoney.com/",
}

#: 进程内缓存时长（秒）
_TTL_QUOTE = 20.0
_TTL_INTRADAY = 30.0
_TTL_DAILY = 600.0
#: 全部数据源失败时允许展示的陈旧缓存上限：宁可标注来源与时间展示旧值，
#: 也不要在服务器被上游临时封禁时让用户连续看到 503。
_STALE_QUOTE = 600.0
_STALE_INTRADAY = 900.0
_STALE_DAILY = 3600.0

#: 每次请求的独立状态（来源厂商与降级告警）。FastAPI 同步路由在线程池中执行，
#: ContextVar 会随 anyio 的工作线程传播且各请求互不共享，避免并发时
#: meta.source / meta.warnings 串味。
_REQUEST_SCOPE: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "market_request_scope", default=None
)


class MarketDataProvider:
    """取主要指数的大盘数据。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 单厂商内部保留的重试次数（默认 0，失败立刻换源）。
        client: 可注入的 httpx 客户端，便于单测用 MockTransport。
        direct_client: 可注入的直连客户端（``trust_env=False``）。
        pool: 可注入的数据源池，便于单测控制轮询与冷却。

    Notes:
        客户端延迟到首次请求才创建：``httpx.Client()`` 的 SSL 上下文构建在本机
        约 4.1 秒，而测试每条用例都会新建 Container，提前创建会拖慢整个套件。
    """

    name = "auto:eastmoney|tencent|sina"
    license_note = "东财 / 腾讯 / 新浪公开行情接口；非官方承诺的开放 API。"

    def __init__(
        self,
        timeout: float = 12.0,
        max_retries: int = 0,
        client: Optional[httpx.Client] = None,
        direct_client: Optional[httpx.Client] = None,
        pool: Optional[MarketSourcePool] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self._owns_client = client is None
        self._owns_direct = direct_client is None
        self._client: Optional[httpx.Client] = client
        self._direct_client: Optional[httpx.Client] = direct_client
        self._quote_cache: Tuple[float, Dict[str, IndexQuote]] = (0.0, {})
        self._intraday_cache: Dict[str, Tuple[float, str, Optional[Decimal], List[IntradayPoint]]] = {}
        self._daily_cache: Dict[Tuple[str, ...], Tuple[float, List[DailyBar]]] = {}
        #: 与上述缓存一一对应的命中厂商，缓存命中时仍需如实回填 meta.source
        self._quote_vendor = ""
        self._intraday_vendors: Dict[str, str] = {}
        self._daily_vendors: Dict[Tuple[str, ...], str] = {}
        self.pool = pool or MarketSourcePool(self)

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
        """不走系统代理的客户端（企业代理与直连二选一）。"""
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

    @staticmethod
    def _scope() -> Dict[str, Any]:
        """获取当前请求的独立状态（来源与告警）。"""
        scope = _REQUEST_SCOPE.get()
        if scope is None:
            scope = {"sources": {}, "warnings": []}
            _REQUEST_SCOPE.set(scope)
        return scope

    @property
    def last_sources(self) -> Dict[str, str]:
        """本次请求实际命中的厂商，写入 meta.source（按请求隔离）。"""
        return self._scope()["sources"]

    @last_sources.setter
    def last_sources(self, value: Dict[str, str]) -> None:
        self._scope()["sources"] = value

    @property
    def warnings(self) -> List[str]:
        """本次请求累积的降级/缓存提示（按请求隔离）。"""
        return self._scope()["warnings"]

    def drain_warnings(self) -> List[str]:
        """取出并清空当前请求的数据源降级提示，供上层写入 meta.warnings。"""
        box = self.warnings
        out = list(box)
        box.clear()
        return out

    def source_status(self) -> Dict[str, Dict[str, object]]:
        """各厂商冷却与失败状态（供运维排查）。"""
        return self.pool.status()

    def _stale_warning(self, capability: str, stamp: float, ttl: float) -> str:
        age = int(time.time() - stamp)
        return (
            f"{capability} 所有数据源暂不可用，展示 {age} 秒前的缓存数据"
            f"（取数 {datetime.fromtimestamp(stamp).strftime('%H:%M:%S')}），稍后自动恢复"
        )

    # ------------------------------------------------------------------ 快照
    def fetch_quotes(
        self, codes: Optional[Sequence[str]] = None, *, force: bool = False
    ) -> List[IndexQuote]:
        """批量取指数当日快照，按 ``INDEXES`` 声明顺序返回。"""
        wanted = [c for c in (codes or list(INDEXES)) if c in INDEXES]
        if not wanted:
            raise MarketDataSourceError("未指定有效的指数代码")

        now = time.time()
        stamp, cached = self._quote_cache
        if not force and cached and now - stamp < _TTL_QUOTE:
            hit = [cached[c] for c in wanted if c in cached]
            if len(hit) == len(wanted):
                if self._quote_vendor:
                    self.last_sources["quotes"] = self._quote_vendor
                return hit

        def action(vendor: str) -> List[IndexQuote]:
            return self.pool.sources[vendor].fetch_quotes(wanted, INDEXES)

        try:
            vendor, result = self.pool.call("快照", action)
            self._quote_vendor = vendor
            self.last_sources["quotes"] = vendor
        except MarketDataSourceError as exc:
            if cached and now - stamp < _STALE_QUOTE:
                self.warnings.append(self._stale_warning("快照", stamp, _TTL_QUOTE))
                if self._quote_vendor:
                    self.last_sources["quotes"] = self._quote_vendor
                hit = [cached[c] for c in wanted if c in cached]
                if hit:
                    return hit
            raise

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
            cached_vendor = self._intraday_vendors.get(code)
            if cached_vendor:
                self.last_sources["intraday"] = cached_vendor
            return cached[1], cached[2], cached[3]

        def action(vendor: str) -> Tuple[str, Optional[Decimal], List[IntradayPoint]]:
            return self.pool.sources[vendor].fetch_intraday(code, meta)

        try:
            vendor, (trade_date, pre_close, points) = self.pool.call("分时", action)
            self._intraday_vendors[code] = vendor
            self.last_sources["intraday"] = vendor
        except MarketDataSourceError:
            if cached and now - cached[0] < _STALE_INTRADAY:
                self.warnings.append(
                    self._stale_warning("分时", cached[0], _TTL_INTRADAY)
                )
                cached_vendor = self._intraday_vendors.get(code)
                if cached_vendor:
                    self.last_sources["intraday"] = cached_vendor
                return cached[1], cached[2], cached[3]
            raise

        # 新浪分时无昨收字段：从当日快照缓存里补，画基准线不依赖厂商
        if pre_close is None:
            quote = self._quote_cache[1].get(code)
            pre_close = quote.pre_close if quote else None
        self._intraday_cache[code] = (now, trade_date, pre_close, points)
        return trade_date, pre_close, points

    # ------------------------------------------------------------------ K 线
    @staticmethod
    def _filter_bars(
        bars: List[DailyBar],
        start: Optional[str],
        end: Optional[str],
        limit: int,
        range_mode: bool,
    ) -> List[DailyBar]:
        """按日期区间过滤；非区间模式沿用「最近 N 根」。"""
        if range_mode:
            out = [
                b for b in bars
                if (not start or b.trade_date >= start) and (not end or b.trade_date <= end)
            ]
            return out
        return bars[-limit:]

    def fetch_bars(
        self,
        code: str,
        period: str = "day",
        limit: int = 60,
        *,
        start: Optional[str] = None,
        end: Optional[str] = None,
        force: bool = False,
    ) -> List[DailyBar]:
        """取某指数日/周/月 K 线，按日期升序。

        Args:
            code: 指数代码。
            period: ``day`` / ``week`` / ``month``。
            limit: K 线根数（非区间模式夹到 ``[5, 1000]``）。
            start: 起始日期 ``YYYY-MM-DD``（含），与 ``end`` 任一非空即进入区间模式。
            end: 结束日期 ``YYYY-MM-DD``（含）。
            force: 忽略进程内缓存。
        """
        meta = INDEXES.get(code)
        if meta is None:
            raise MarketDataSourceError(f"不支持的指数代码：{code}")
        if period not in KLINE_PERIODS:
            raise MarketDataSourceError(f"不支持的 K 线周期：{period}")
        range_mode = bool(start or end)
        limit = max(5, min(int(limit), 1000))
        fetch_limit = 6000 if range_mode else limit

        now = time.time()
        key = (
            (code, period, start or "", end or "")
            if range_mode
            else (code, period, "", "", limit)
        )
        cached = self._daily_cache.get(key)
        if (
            not force
            and cached
            and now - cached[0] < _TTL_DAILY
            and (range_mode or len(cached[1]) >= limit)
        ):
            cached_vendor = self._daily_vendors.get(key)
            if cached_vendor:
                self.last_sources["bars:" + period] = cached_vendor
            return self._filter_bars(cached[1], start, end, limit, range_mode)

        def action(vendor: str) -> List[DailyBar]:
            return self.pool.sources[vendor].fetch_bars(
                code, meta, period, fetch_limit, start=start, end=end
            )

        try:
            vendor, bars = self.pool.call(period.upper() + "K线", action)
            self._daily_vendors[key] = vendor
            self.last_sources["bars:" + period] = vendor
        except MarketDataSourceError:
            if cached and now - cached[0] < _STALE_DAILY:
                self.warnings.append(
                    self._stale_warning(period + " K 线", cached[0], _TTL_DAILY)
                )
                cached_vendor = self._daily_vendors.get(key)
                if cached_vendor:
                    self.last_sources["bars:" + period] = cached_vendor
                return self._filter_bars(cached[1], start, end, limit, range_mode)
            raise

        bars.sort(key=lambda b: b.trade_date)
        # 区间键可能随用户操作增长，限制缓存条目避免无界增长
        if len(self._daily_cache) >= 48:
            for old_key in sorted(self._daily_cache, key=lambda k: self._daily_cache[k][0])[:24]:
                self._daily_cache.pop(old_key, None)
                self._daily_vendors.pop(old_key, None)
        self._daily_cache[key] = (now, bars)
        self._daily_vendors[key] = vendor
        return self._filter_bars(bars, start, end, limit, range_mode)

    def fetch_daily(
        self, code: str, limit: int = 60, *, force: bool = False
    ) -> List[DailyBar]:
        """兼容旧接口：取日线（等价于 ``fetch_bars(code, "day", limit)``）。"""
        return self.fetch_bars(code, "day", limit, force=force)
