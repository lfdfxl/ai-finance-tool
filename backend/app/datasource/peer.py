"""同业对比数据源：腾讯实时行情 + 东方财富 F10。

用途: 为「同业对比」提供逐股快照、财报指标、行业归属与行业成分股。
模块: datasource.peer
作者: WorkBuddy
创建/更新时间: 2026-10-27
依赖: httpx

为什么单独一个模块（不复用 EastmoneyProvider）:
    1. 这里的两个上游与 K 线/估值链路**完全不同**（腾讯 `qt.gtimg.cn`、
       东财 `emweb`/`datacenter-web`），失败域也不同；分开便于各自回退与限流。
    2. 2026-10-27 实测：东财 ``push2.eastmoney.com`` 全域名（含编号节点）
       在连续约 8 次请求后开始整体掐断连接（``RemoteProtocolError``），
       而同刻 ``push2his``（K 线）、``emweb``、``datacenter-web``、腾讯均正常。
       因此本模块**刻意不依赖 push2**：行情走腾讯，行业与财报走 emweb/datacenter。

字段口径（全部实测核对，勿凭记忆修改）:
    腾讯 ``~`` 分隔字段的下标见 ``T_*`` 常量。2026-10-27 用 600519 与东财
    push2 逐项对齐过：PE(TTM) 20.72、PB 6.72、总市值 16875.85 亿、
    换手率 0.33、量比 1.00、PE动 18.95、PE静 20.50 —— 全部相等。
    东财 F10 财报字段为**具名**列（``ROEJQ`` / ``XSMLL`` / ``ZCFZL`` 等），
    且与 push2 的 ``f173/f186/f188`` 完全一致，确认后者的口径是
    **最新报告期**（如 2026 中报），**不是 TTM** —— 展示时必须标注报告期。
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import httpx

from app.datasource.base import ProviderUnavailableError

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ 常量

#: 腾讯批量行情地址（一次可查多只，用逗号分隔）
_TENCENT_QUOTE_URL = "https://qt.gtimg.cn/q="
#: 单次批量查询的代码数上限。实测 3 只正常；取 40 留足余量，避免 URL 过长。
_TENCENT_BATCH_SIZE = 40

#: 东财 F10 公司概况（含所属板块层级）
_EM_CORE_URL = "https://emweb.securities.eastmoney.com/PC_HSF10/CoreConception/PageAjax"
#: 东财数据中心（财报指标 / 板块成分）
_EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

#: 腾讯行情字段下标（0 起，``~`` 分隔）
T_NAME = 1
T_CODE = 2
T_PRICE = 3
T_PREV_CLOSE = 4
T_OPEN = 5
T_VOLUME = 6            # 手
T_TIME = 30
T_CHANGE = 31
T_CHANGE_PCT = 32
T_HIGH = 33
T_LOW = 34
T_AMOUNT_WAN = 37       # 成交额（万元）
T_TURNOVER_RATE = 38    # 换手率 %
T_PE_TTM = 39
T_AMPLITUDE = 43        # 振幅 %
T_FLOAT_MCAP_YI = 44    # 流通市值（亿元）
T_TOTAL_MCAP_YI = 45    # 总市值（亿元）
T_PB = 46
T_VOLUME_RATIO = 49     # 量比
T_PE_DYNAMIC = 52
T_PE_STATIC = 53
T_HIGH_52W = 67         # 近一年最高
T_LOW_52W = 68          # 近一年最低
T_TOTAL_SHARES = 72
T_FLOAT_SHARES = 73

#: 行情字段数下限（低于此值视为上游改版，拒绝解析）
_T_MIN_FIELDS = 74

#: 腾讯代码前缀（A 股）
_TENCENT_PREFIX: Dict[str, str] = {
    "6": "sh", "5": "sh", "9": "sh",
    "0": "sz", "3": "sz", "2": "sz",
    "4": "bj", "8": "bj",
}

#: 东财 SECUCODE 后缀
_EM_SUFFIX: Dict[str, str] = {
    "6": "SH", "5": "SH", "9": "SH",
    "0": "SZ", "3": "SZ", "2": "SZ",
    "4": "BJ", "8": "BJ",
}

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

_QUOTE_LINE_RE = re.compile(r'v_(\w+)="([^"]*)"')


# ------------------------------------------------------------------ 数据结构


@dataclass(frozen=True)
class Quote:
    """一只 A 股的实时快照（腾讯口径）。

    Attributes:
        code: 6 位代码。
        name: 证券简称。
        price: 最新价（元）。
        prev_close: 昨收（元）。
        change: 涨跌额（元）。
        change_pct: 涨跌幅（%）。
        high: 当日最高（元）。
        low: 当日最低（元）。
        amount: 成交额（元）。
        turnover_rate: 换手率（%）。
        volume_ratio: 量比。
        amplitude: 振幅（%）。
        pe_ttm: 市盈率 TTM（倍）。
        pe_dynamic: 市盈率（动态，倍）。
        pe_static: 市盈率（静态，倍）。
        pb: 市净率（倍）。
        total_mcap: 总市值（元）。
        float_mcap: 流通市值（元）。
        high_52w: 近一年最高（元）。
        low_52w: 近一年最低（元）。
        total_shares: 总股本（股）。
        float_shares: 流通股本（股）。
        quote_time: 上游行情时间（``YYYY-MM-DD HH:MM:SS``）。
        source: 来源标识。
    """

    code: str
    name: str
    price: Optional[Decimal]
    prev_close: Optional[Decimal]
    change: Optional[Decimal]
    change_pct: Optional[Decimal]
    high: Optional[Decimal]
    low: Optional[Decimal]
    amount: Optional[Decimal]
    turnover_rate: Optional[Decimal]
    volume_ratio: Optional[Decimal]
    amplitude: Optional[Decimal]
    pe_ttm: Optional[Decimal]
    pe_dynamic: Optional[Decimal]
    pe_static: Optional[Decimal]
    pb: Optional[Decimal]
    total_mcap: Optional[Decimal]
    float_mcap: Optional[Decimal]
    high_52w: Optional[Decimal]
    low_52w: Optional[Decimal]
    total_shares: Optional[Decimal]
    float_shares: Optional[Decimal]
    quote_time: str = ""
    source: str = "tencent:qt.gtimg.cn"


@dataclass(frozen=True)
class FinancialReport:
    """最新一期财报关键指标（东财 F10 口径，具名字段）。

    Attributes:
        code: 6 位代码。
        report_date: 报告期（``YYYY-MM-DD``）。
        report_name: 报告期中文名，如「2026中报」。
        roe: 加权净资产收益率（%）。
        gross_margin: 销售毛利率（%）。
        net_margin: 销售净利率（%）。
        debt_ratio: 资产负债率（%）。
        revenue_growth: 营业总收入同比（%）。
        profit_growth: 归母净利润同比（%）。
        revenue: 营业总收入（元）。
        net_profit: 归母净利润（元）。
        eps: 基本每股收益（元）。
        bps: 每股净资产（元）。
        source: 来源标识。
    """

    code: str
    report_date: str
    report_name: str
    roe: Optional[Decimal]
    gross_margin: Optional[Decimal]
    net_margin: Optional[Decimal]
    debt_ratio: Optional[Decimal]
    revenue_growth: Optional[Decimal]
    profit_growth: Optional[Decimal]
    revenue: Optional[Decimal]
    net_profit: Optional[Decimal]
    eps: Optional[Decimal]
    bps: Optional[Decimal]
    source: str = "eastmoney:RPT_F10_FINANCE_MAINFINADATA"


@dataclass(frozen=True)
class IndustryMembership:
    """个股所属行业（东财板块层级）。

    Attributes:
        code: 6 位代码。
        board_code: 二级行业板块代码（纯数字，如 ``1277``）。
        board_name: 二级行业名（如「白酒Ⅱ」）。
        parent_name: 一级行业名（如「食品饮料」）。
        level: 采用的层级（2=二级行业；1=无二级时的兜底）。
        source: 来源标识。
    """

    code: str
    board_code: str
    board_name: str
    parent_name: str
    level: int
    source: str = "eastmoney:PC_HSF10.CoreConception"


@dataclass(frozen=True)
class BoardMember:
    """行业板块的一只成分股。

    Attributes:
        code: 6 位代码。
        name: 证券简称。
        secucode: 东财 SECUCODE（如 ``600519.SH``）。
    """

    code: str
    name: str
    secucode: str


# ------------------------------------------------------------------ 工具


def to_decimal(value: Any) -> Optional[Decimal]:
    """把上游数值转 ``Decimal``；空值/``-``/非法返回 ``None``。

    Args:
        value: 原始值。

    Returns:
        Decimal 或 None。
    """
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "-", "--", "None"):
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def tencent_code(code: str) -> str:
    """6 位 A 股代码 -> 腾讯代码（如 ``sh600519``）。"""
    prefix = _TENCENT_PREFIX.get(code[:1])
    if prefix is None:
        raise ProviderUnavailableError(f"无法识别的 A 股代码: {code!r}")
    return f"{prefix}{code}"


def secucode(code: str) -> str:
    """6 位 A 股代码 -> 东财 SECUCODE（如 ``600519.SH``）。"""
    suffix = _EM_SUFFIX.get(code[:1])
    if suffix is None:
        raise ProviderUnavailableError(f"无法识别的 A 股代码: {code!r}")
    return f"{code}.{suffix}"


class TTLCache:
    """极简线程安全 TTL 缓存。

    用于避免同一批代码在短时间内重复打上游 —— 实测东财部分域名会因
    请求密集而整体掐断连接，缓存是必要的保护，不只是性能优化。

    Args:
        ttl: 存活秒数。
        max_size: 最大条目数，超出时清空（够用即可，不做 LRU）。
    """

    def __init__(self, ttl: float, max_size: int = 256) -> None:
        self.ttl = ttl
        self.max_size = max_size
        self._data: Dict[Any, Tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: Any) -> Any:
        """取缓存；过期或不存在返回 None。"""
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            ts, value = item
            if time.time() - ts > self.ttl:
                self._data.pop(key, None)
                return None
            return value

    def set(self, key: Any, value: Any) -> None:
        """写缓存。"""
        with self._lock:
            if len(self._data) >= self.max_size:
                self._data.clear()
            self._data[key] = (time.time(), value)

    def clear(self) -> None:
        """清空缓存（测试用）。"""
        with self._lock:
            self._data.clear()


# ------------------------------------------------------------------ Provider


class PeerDataProvider:
    """同业对比数据源。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 失败重试次数（指数退避）。
        client: 可注入的 httpx.Client（测试时替换为 MockTransport）。

    Example:
        >>> p = PeerDataProvider()  # doctest: +SKIP
        >>> p.fetch_quotes(["600519"])["600519"].name
        '贵州茅台'
    """

    name = "peer"
    license_note = (
        "腾讯财经公开行情接口（qt.gtimg.cn）与东方财富公开网页接口"
        "（emweb / datacenter-web）。均为非官方承诺的开放 API，"
        "可用性与使用条款由数据提供方决定；生产环境请替换为已授权数据源。"
    )

    def __init__(
        self,
        timeout: float = 12.0,
        max_retries: int = 2,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        #: 延迟到首次请求才创建。
        #:
        #: 为什么不在 __init__ 里建：``httpx.Client()`` 要构建 SSL 上下文，
        #: 本机实测**单次约 4.1 秒**。Container 每个进程建一次尚可接受，
        #: 但测试里每个用例都会新建 Container —— 未使用同业对比的用例也要白付 4 秒，
        #: 实测把 264 个用例的套件从 ~1 分钟拖到 5 分钟以上。
        self._client: Optional[httpx.Client] = client
        #: 实时快照缓存（60 秒：盘中足够新，又能挡住重复请求）
        self._quote_cache = TTLCache(ttl=60.0, max_size=64)
        #: 财报缓存（6 小时：季报频率，短时不会变）
        self._fin_cache = TTLCache(ttl=6 * 3600.0, max_size=512)
        #: 行业归属缓存（6 小时）
        self._ind_cache = TTLCache(ttl=6 * 3600.0, max_size=512)
        #: 板块成分缓存（1 小时）
        self._member_cache = TTLCache(ttl=3600.0, max_size=64)

    # -------------------------------------------------------------- 基础

    @property
    def client(self) -> httpx.Client:
        """按需创建 HTTP 客户端（首次调用时才建，见 ``__init__`` 的说明）。"""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout, headers=_DEFAULT_HEADERS, follow_redirects=True
            )
        return self._client

    def available(self) -> bool:
        """无需凭证，恒为可用。"""
        return True

    def close(self) -> None:
        """关闭底层连接池（从未创建过则跳过）。"""
        if self._client is not None:
            self._client.close()
            self._client = None

    def _get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        referer: str = "https://gu.qq.com/",
    ) -> httpx.Response:
        """带重试的 GET。

        Args:
            url: 地址。
            params: 查询参数。
            referer: Referer 头（部分接口要求）。

        Returns:
            httpx 响应。

        Raises:
            ProviderUnavailableError: 重试后仍失败。
        """
        headers = {"Referer": referer}
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.client.get(url, params=params, headers=headers)
                if resp.status_code == 429:
                    raise ProviderUnavailableError("上游限流(429)")
                resp.raise_for_status()
                return resp
            except ProviderUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001 - 网络/解析异常统一降级
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(0.3 * (2 ** attempt))
        logger.warning("同业数据源调用失败 url=%s err=%s", url, last_err)
        raise ProviderUnavailableError(f"上游不可用: {last_err}") from last_err

    # -------------------------------------------------------------- 行情

    def fetch_quotes(self, codes: Sequence[str]) -> Dict[str, Quote]:
        """批量拉取实时快照（腾讯）。

        腾讯接口支持一次查多只，因此 N 只股票只需 ``ceil(N/40)`` 次请求 ——
        这对「取整个行业成分股再算中位数」是决定性的。

        Args:
            codes: 6 位 A 股代码序列。

        Returns:
            ``{code: Quote}``。无行情的代码不会出现在结果里。
        """
        uniq = [c for c in dict.fromkeys(codes) if c]
        out: Dict[str, Quote] = {}
        missing = [c for c in uniq if self._quote_cache.get(c) is None]
        for code in uniq:
            cached = self._quote_cache.get(code)
            if cached is not None:
                out[code] = cached

        for start in range(0, len(missing), _TENCENT_BATCH_SIZE):
            chunk = missing[start : start + _TENCENT_BATCH_SIZE]
            query = ",".join(tencent_code(c) for c in chunk)
            try:
                resp = self._get(_TENCENT_QUOTE_URL + query)
            except ProviderUnavailableError:
                if out:
                    logger.warning("腾讯行情部分批次失败，返回已取得的部分")
                    continue
                raise
            text = _decode_gbk(resp.content)
            for code, quote in _parse_tencent_quotes(text).items():
                self._quote_cache.set(code, quote)
                out[code] = quote
        return out

    # -------------------------------------------------------------- 财报

    def fetch_financials_bulk(self, codes: Sequence[str]) -> Dict[str, FinancialReport]:
        """批量拉取多只股票的最新一期财报指标。

        为什么批量：东财 ``filter`` 支持 ``(SECUCODE in (...))``，配合
        ``sortColumns=REPORT_DATE&sortTypes=-1``，同一页里每只股票的
        **首次出现**就是它自己最新的一期 —— 一次请求即可覆盖数十只，
        这使「财务类指标的行业基准」成为可行（逐只拉要几十次请求）。

        Args:
            codes: 6 位 A 股代码序列。

        Returns:
            ``{code: FinancialReport}``；取不到财报的代码不会出现。
        """
        uniq = [c for c in dict.fromkeys(codes) if c]
        out: Dict[str, FinancialReport] = {}
        missing: List[str] = []
        for code in uniq:
            cached = self._fin_cache.get(code)
            if cached is not None:
                out[code] = cached
            else:
                missing.append(code)

        # 单条 URL 不宜过长，按 50 只一批
        for start in range(0, len(missing), 50):
            chunk = missing[start : start + 50]
            filter_expr = (
                '(SECUCODE in ("' + '","'.join(secucode(c) for c in chunk) + '"))'
            )
            size = min(200, max(60, len(chunk) * 2))
            payload = self._get(
                _EM_DATACENTER_URL,
                {
                    "reportName": "RPT_F10_FINANCE_MAINFINADATA",
                    "columns": (
                        "SECUCODE,SECURITY_CODE,REPORT_DATE,REPORT_DATE_NAME,EPSJB,BPS,"
                        "ROEJQ,XSMLL,XSJLL,ZCFZL,TOTALOPERATEREVE,TOTALOPERATEREVETZ,"
                        "PARENTNETPROFIT,PARENTNETPROFITTZ"
                    ),
                    "filter": filter_expr,
                    "pageNumber": "1",
                    "pageSize": str(size),
                    "sortColumns": "REPORT_DATE",
                    "sortTypes": "-1",
                    "source": "HSF10",
                    "client": "PC",
                },
                referer="https://emweb.securities.eastmoney.com/",
            ).json()
            rows = ((payload or {}).get("result") or {}).get("data") or []
            seen: set[str] = set()
            for row in rows:
                code = str(row.get("SECURITY_CODE") or "")
                if code in seen or code not in chunk:
                    continue
                seen.add(code)
                report = FinancialReport(
                    code=code,
                    report_date=str(row.get("REPORT_DATE") or "")[:10],
                    report_name=str(row.get("REPORT_DATE_NAME") or ""),
                    roe=to_decimal(row.get("ROEJQ")),
                    gross_margin=to_decimal(row.get("XSMLL")),
                    net_margin=to_decimal(row.get("XSJLL")),
                    debt_ratio=to_decimal(row.get("ZCFZL")),
                    revenue_growth=to_decimal(row.get("TOTALOPERATEREVETZ")),
                    profit_growth=to_decimal(row.get("PARENTNETPROFITTZ")),
                    revenue=to_decimal(row.get("TOTALOPERATEREVE")),
                    net_profit=to_decimal(row.get("PARENTNETPROFIT")),
                    eps=to_decimal(row.get("EPSJB")),
                    bps=to_decimal(row.get("BPS")),
                )
                self._fin_cache.set(code, report)
                out[code] = report
        return out

    # -------------------------------------------------------------- 行业

    def fetch_industries(self, codes: Sequence[str]) -> Dict[str, IndustryMembership]:
        """批量取多只股票的行业归属（含一级/二级层级）。

        口径（实测 600519 / 000858 / 601398 / 300750 / 002304 五例一致）：
        ``BOARD_RANK`` 1/2/3 依次为一级/二级/三级行业；4 以后是地区、概念、
        风格、指数成分，**不能当同业**。优先取二级（rank=2），无二级时退回一级。

        实现上分两次查询（rank=1 与 rank=2），按 SECUCODE 关联，
        比逐只调 ``CoreConception`` 少一个数量级的请求。

        Args:
            codes: 6 位 A 股代码序列。

        Returns:
            ``{code: IndustryMembership}``。
        """
        uniq = [c for c in dict.fromkeys(codes) if c]
        out: Dict[str, IndustryMembership] = {}
        missing: List[str] = []
        for code in uniq:
            cached = self._ind_cache.get(code)
            if cached is not None:
                out[code] = cached
            else:
                missing.append(code)
        if not missing:
            return out

        by_rank: Dict[int, Dict[str, Tuple[str, str]]] = {1: {}, 2: {}}
        filter_expr = (
            '(SECUCODE in ("' + '","'.join(secucode(c) for c in missing) + '"))'
        )
        for rank in (1, 2):
            payload = self._get(
                _EM_DATACENTER_URL,
                {
                    "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
                    "columns": "SECUCODE,SECURITY_CODE,BOARD_CODE,BOARD_NAME,BOARD_RANK",
                    "filter": filter_expr + f"(BOARD_RANK={rank})",
                    "pageNumber": "1",
                    "pageSize": str(max(50, len(missing) * 2)),
                    "source": "HSF10",
                    "client": "PC",
                },
                referer="https://emweb.securities.eastmoney.com/",
            ).json()
            rows = ((payload or {}).get("result") or {}).get("data") or []
            for row in rows:
                code = str(row.get("SECURITY_CODE") or "")
                if code not in missing or code in by_rank[rank]:
                    continue
                by_rank[rank][code] = (
                    str(row.get("BOARD_CODE") or ""),
                    str(row.get("BOARD_NAME") or ""),
                )

        for code in missing:
            level2 = by_rank[2].get(code)
            level1 = by_rank[1].get(code)
            chosen = level2 or level1
            if not chosen:
                continue
            board_code, board_name = chosen
            if not board_code or not board_name:
                continue
            membership = IndustryMembership(
                code=code,
                board_code=board_code,
                board_name=board_name,
                parent_name=(level1[1] if level1 else board_name),
                level=2 if level2 else 1,
            )
            self._ind_cache.set(code, membership)
            out[code] = membership
        return out

    def fetch_board_members(self, board_code: str) -> List[BoardMember]:
        """取行业板块成分股（东财 F10 板块表）。

        过滤掉 B 股（``200xxx`` / ``900xxx``）：它们以港币/美元计价，
        市盈率、市净率与 A 股不可比，混进中位数会污染行业基准。

        Args:
            board_code: 纯数字板块代码（如 ``1277``）。

        Returns:
            成分股列表（已去重、已剔除 B 股）。
        """
        cached = self._member_cache.get(board_code)
        if cached is not None:
            return list(cached)

        members: List[BoardMember] = []
        seen: set[str] = set()
        page = 1
        while page <= 10:
            payload = self._get(
                _EM_DATACENTER_URL,
                {
                    "reportName": "RPT_F10_CORETHEME_BOARDTYPE",
                    "columns": (
                        "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,"
                        "BOARD_CODE,BOARD_NAME"
                    ),
                    "filter": f'(BOARD_CODE="{board_code}")',
                    "pageNumber": str(page),
                    "pageSize": "200",
                    "source": "HSF10",
                    "client": "PC",
                },
                referer="https://emweb.securities.eastmoney.com/",
            ).json()
            result = (payload or {}).get("result") or {}
            rows = result.get("data") or []
            if not rows:
                break
            for row in rows:
                code = str(row.get("SECURITY_CODE") or "")
                if len(code) != 6 or not code.isdigit() or code in seen:
                    continue
                if code.startswith("200") or code.startswith("900"):
                    continue  # B 股不计入 A 股同业基准
                seen.add(code)
                members.append(
                    BoardMember(
                        code=code,
                        name=str(row.get("SECURITY_NAME_ABBR") or ""),
                        secucode=str(row.get("SECUCODE") or ""),
                    )
                )
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1

        self._member_cache.set(board_code, tuple(members))
        return members


# ------------------------------------------------------------------ 解析


def _decode_gbk(raw: bytes) -> str:
    """腾讯行情接口返回 GBK，``response.text`` 会按 UTF-8 猜错，必须显式解码。"""
    for enc in ("gbk", "gb18030", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_tencent_quotes(text: str) -> Dict[str, Quote]:
    """解析腾讯批量行情文本。

    Args:
        text: ``v_sh600519="1~贵州茅台~..."`` 形式的原文。

    Returns:
        ``{code: Quote}``。

    Raises:
        ProviderUnavailableError: 字段数不足，视为上游改版。
    """
    out: Dict[str, Quote] = {}
    for match in _QUOTE_LINE_RE.finditer(text):
        body = match.group(2)
        if not body:
            continue
        parts = body.split("~")
        if len(parts) < _T_MIN_FIELDS:
            logger.warning("腾讯行情字段数异常(%d)，跳过 %s", len(parts), match.group(1))
            continue
        code = parts[T_CODE].strip()
        if not (len(code) == 6 and code.isdigit()):
            continue
        out[code] = Quote(
            code=code,
            name=re.sub(r"\s+", "", parts[T_NAME]),
            price=to_decimal(parts[T_PRICE]),
            prev_close=to_decimal(parts[T_PREV_CLOSE]),
            change=to_decimal(parts[T_CHANGE]),
            change_pct=to_decimal(parts[T_CHANGE_PCT]),
            high=to_decimal(parts[T_HIGH]),
            low=to_decimal(parts[T_LOW]),
            amount=_scale(to_decimal(parts[T_AMOUNT_WAN]), Decimal("10000")),
            turnover_rate=to_decimal(parts[T_TURNOVER_RATE]),
            volume_ratio=to_decimal(parts[T_VOLUME_RATIO]),
            amplitude=_scale(to_decimal(parts[T_AMPLITUDE]), Decimal("1")),
            pe_ttm=to_decimal(parts[T_PE_TTM]),
            pe_dynamic=to_decimal(parts[T_PE_DYNAMIC]),
            pe_static=to_decimal(parts[T_PE_STATIC]),
            pb=to_decimal(parts[T_PB]),
            total_mcap=_scale(to_decimal(parts[T_TOTAL_MCAP_YI]), Decimal("100000000")),
            float_mcap=_scale(to_decimal(parts[T_FLOAT_MCAP_YI]), Decimal("100000000")),
            high_52w=to_decimal(parts[T_HIGH_52W]),
            low_52w=to_decimal(parts[T_LOW_52W]),
            total_shares=to_decimal(parts[T_TOTAL_SHARES]),
            float_shares=to_decimal(parts[T_FLOAT_SHARES]),
            quote_time=_format_tencent_time(parts[T_TIME]),
        )
    if not out:
        raise ProviderUnavailableError("腾讯行情返回为空或格式不可识别")
    return out


def _scale(value: Optional[Decimal], factor: Decimal) -> Optional[Decimal]:
    """按倍数换算单位（None 透传）。"""
    return None if value is None else value * factor


def _format_tencent_time(raw: str) -> str:
    """``20261026161450`` -> ``2026-10-26 16:14:50``。"""
    text = raw.strip()
    if len(text) != 14 or not text.isdigit():
        return ""
    return (
        f"{text[0:4]}-{text[4:6]}-{text[6:8]} "
        f"{text[8:10]}:{text[10:12]}:{text[12:14]}"
    )
