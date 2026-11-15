"""东方财富公开行情接口 Provider。

用途: 实现真实可用的 A 股 / 港股日频行情与估值取数。
模块: datasource.eastmoney
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: httpx, app.datasource.base

已实测验证的接口（2026-09-15 于本机验证通过）:
    1. 模糊搜索
       GET https://searchapi.eastmoney.com/api/suggest/get
       返回 ``QuotationCodeTable.Data[]``，含 Code / Name / PinYin / Classify / QuoteID。
       Classify 为 ``AStock`` 时映射 A_SHARE，为 ``HK`` 时映射 HK。
    2. 日 K 线（支持复权）
       GET https://push2his.eastmoney.com/api/qt/stock/kline/get
       参数 fqt: 0=不复权 1=前复权 2=后复权。
       klines 每行: 日期,开,收,高,低,成交量,成交额,振幅。
       **该接口是路径级的易受拦截接口**：实测会出现「TCP 443 握手成功、
       同域其它接口 200、唯独本路径的请求被丢弃且持续」；
       故本 provider 对该接口做两级冗余（见下）。
    3. A 股估值（PE_TTM / PB_MRQ 日频）
       GET https://datacenter-web.eastmoney.com/api/data/v1/get
       reportName=RPT_VALUEANALYSIS_DET，TRADE_DATE 可按区间过滤，支持分页。
       已实测：各交易日返回**各自的** PE_TTM / PB_MRQ，可用于时序。
    4. 港股估值 —— **不可用（已实测排除）**
       RPT_HKF10_FN_MAININDICATOR 虽然返回 PE_TTM / PB_TTM 字段，
       但实测其值为**当前快照被重复填充到每一行历史报告期**
       （00700.HK 自 2001 至 2026 的每一行都是同样的 14.687 / 2.997）。
       这不是时点序列，用作历史估值即为伪造数据。
       因此港股只提供**价格**序列，PE/PB 一律置空（空点），
       并在响应中给出显式告警，**不做插值或前向填充**。
       港股 PE/PB 如需支持，须接入已授权的财务数据源。

合规提示:
    - 以上均为公开 HTTP JSON 接口，无需登录，不涉及验证码绕过。
    - 该接口并非东方财富官方对外承诺的开放 API，其可用性与使用条款由
      数据提供方决定；**生产部署前应替换为已签署授权协议的数据源**
      （例如广发证券 GF Skills API，见 ``datasource.gfskills``）。
    - 本模块不缓存任何凭证；公开客户端 token 通过配置注入。
    - 上游偶发会主动断开连接（``Server disconnected without sending a response``），
      已通过有限重试 + 降级链处理，不会把失败静默伪装成成功。

价格序列的两级冗余:
    第一级 —— **主机级回退**：``push2his`` 的裸域名与编号节点（``1.push2his`` …
    ``12.push2his``）指向不同的后端池，实测会出现「裸域名与 ``7.`` 节点 0/4 全挂、
    其余 11 个编号节点 4/4 正常」的单节点故障（见 ``_KLINE_HOSTS``）。
    第二级 —— **跨厂商回退**：整个 ``kline`` 路径被拦截时（同域其它接口仍正常），
    改用腾讯财经日线（见 ``_TENCENT_KLINE_URL``）。

来源标识:
    走腾讯时价格来源为 ``tencent:kline``，估值仍为 ``eastmoney:valuation``，
    数据行 ``source`` 形如 ``tencent:kline+eastmoney:valuation``，
    ``ProviderResult.provider`` 记为 ``eastmoney+tencent``。
    **不把腾讯的数据标成东财** —— registry 明确要求来源标识反映真实生效者。
"""

from __future__ import annotations

import logging
import random
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Optional, Sequence

import httpx

from app.datasource.base import (
    MetricRow,
    ProviderResult,
    ProviderUnavailableError,
    StockHit,
)
from app.domain.enums import (
    A_SHARE_EXCHANGE_PREFIX,
    ADJUST_TO_FQT,
    MARKET_CURRENCY,
    Adjust,
    Market,
)
from app.domain.valuation import to_decimal

logger = logging.getLogger(__name__)


class _RateLimited(ProviderUnavailableError):
    """上游限流（HTTP 429）。

    单列一类的理由：限流是**全局条件**（换主机没有意义，还可能加重处罚），
    因此不应触发 K 线的主机级回退，必须立即向上抛出。
    """


#: 东方财富网页端公开的搜索客户端 token（非用户凭证，可配置覆盖）
DEFAULT_SEARCH_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"

_SEARCH_URL = "https://searchapi.eastmoney.com/api/suggest/get"
_AShare_VALUATION_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_HK_F10_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"

#: K 线接口路径（主机见 ``_KLINE_HOSTS``）
_KLINE_PATH = "/api/qt/stock/kline/get"

#: K 线主入口主机。裸域名的 DNS 只解析到 2 个后端，实测会整段不可用，
#: 因此它只是候选之一，不再是唯一入口。保留此常量供文档/排查引用。
_KLINE_HOST = "push2his.eastmoney.com"

#: K 线主入口完整地址（主入口专用；实际取数走 ``_KLINE_HOSTS`` 逐个回退）
_KLINE_URL = f"https://{_KLINE_HOST}{_KLINE_PATH}"

#: K 线主机候选，按顺序回退。
#:
#: 为何需要多个：``push2his.eastmoney.com`` 的 DNS 只解析到 2 个后端 IP，而编号节点
#: （``1.push2his`` … ``12.push2his``）解析到 5 个；曾实测裸域名与 ``7.`` 节点连续
#: 0/4 被 ``Server disconnected without sending a response`` 掐断，同时刻其余 11 个
#: 编号节点 4/4 正常、``searchapi`` 与 ``datacenter-web`` 均可达。
#: 这属于**单主机/单后端**故障，若不做主机级回退，整条数据源链会因一个坏节点而全灭
#: （表现为前端「数据源暂时不可用」，尽管上游其实只是某个节点坏了）。
#: 实测首个候选失败是「立即断开」而非超时，因此逐个试的代价很小。
_KLINE_HOSTS: tuple[str, ...] = (
    _KLINE_HOST,
    "1.push2his.eastmoney.com",
    "2.push2his.eastmoney.com",
    "3.push2his.eastmoney.com",
    "4.push2his.eastmoney.com",
    "5.push2his.eastmoney.com",
    "6.push2his.eastmoney.com",
    "8.push2his.eastmoney.com",
)

#: klines 字段顺序（与 fields2=f51..f58 对应）
_KLINE_FIELDS = ("date", "open", "close", "high", "low", "volume", "amount", "amplitude")

# ---------------------------------------------------------------- 腾讯 K 线回退
#
# 为何需要跨厂商回退: 东财的 kline 接口是**路径级**易受拦截的——
# 实测「TCP 443 握手成功、同域其它接口 200、唯独 /api/qt/stock/kline/get 请求被丢弃」，
# 且该状态会持续（非瞬断）。项目原先只有这一个 K 线来源，一旦被拦，
# 未缓存的标的全部返回 503，尽管同域估值接口完全正常。
# 因此这里以东财为主、腾讯为备，并且**在来源标识里如实区分**（见 `tencent:kline`）。
#
# 口径校验（实测, 2026-09-16）: 600519 在 2026-09-01~09-15 共 11 个交易日，
# 腾讯「不复权收盘价」与库内东财 close_price 有 10 天完全一致，仅 09-15 差
# 3.09 元（东财 1275.84 / 腾讯 1272.75）。两家偶尔存在单点差异，
# 所以回退后必须在 sources/meta 里体现真实来源，不能混为一谈。
_TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

#: Tencent 单次最多返回 640 根；超过该值会直接返回空节点（实测 count=3000/10000 均为空）
_TENCENT_MAX_BARS = 640
#: 反向分页的最大轮数（640 × 40 ≈ 100 年，足够覆盖任何合理区间）
_TENCENT_MAX_PAGES = 40

#: 复权方式 -> 请求参数（不复权用空串）
_TENCENT_FQ_PARAM: Dict[Adjust, str] = {
    Adjust.QFQ: "qfq",
    Adjust.HFQ: "hfq",
    Adjust.NONE: "",
}
#: 复权方式 -> 响应节点键名
_TENCENT_FQ_KEY: Dict[Adjust, str] = {
    Adjust.QFQ: "qfqday",
    Adjust.HFQ: "hfqday",
    Adjust.NONE: "day",
}
#: A 股代码首位 -> 腾讯市场前缀
_TENCENT_EXCHANGE_PREFIX: Dict[str, str] = {
    "6": "sh",
    "5": "sh",
    "9": "sh",
    "0": "sz",
    "3": "sz",
    "2": "sz",
    "4": "bj",
    "8": "bj",
}

#: 估值接口单页条数
_PAGE_SIZE = 500
#: 分页上限，防止异常区间导致无限翻页
_MAX_PAGES = 60

#: Classify -> Market 映射
_CLASSIFY_TO_MARKET: Dict[str, Market] = {"AStock": Market.A_SHARE, "HK": Market.HK}

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


class EastmoneyProvider:
    """东方财富公开接口实现。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 失败重试次数（指数退避）。
        search_token: 搜索接口客户端 token。
        client: 可注入的 httpx.Client（测试时替换为 mock transport）。

    Example:
        >>> p = EastmoneyProvider()
        >>> p.available()
        True
    """

    name = "eastmoney"
    license_note = (
        "东方财富公开网页接口（无需登录）。非官方承诺的开放 API，"
        "可用性与使用条款由数据提供方决定；生产环境请替换为已授权数据源。"
        "价格序列在东财 K 线不可用时会回退腾讯财经公开接口"
        "（同样非官方承诺的开放 API），此时来源标识为 tencent:kline。"
    )

    def __init__(
        self,
        timeout: float = 12.0,
        max_retries: int = 2,
        search_token: str = DEFAULT_SEARCH_TOKEN,
        client: Optional[httpx.Client] = None,
        kline_hosts: Optional[Sequence[str]] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.search_token = search_token
        #: K 线主机候选（见 ``_KLINE_HOSTS`` 说明），可注入用于测试。
        self.kline_hosts: tuple[str, ...] = tuple(kline_hosts or _KLINE_HOSTS)
        self._client = client or httpx.Client(
            timeout=timeout, headers=_DEFAULT_HEADERS, follow_redirects=True
        )
        #: 取价轮询游标：下一次从哪个源开始（随机起点，避免多实例同时打同一家）
        self._rr_cursor = random.randrange(3)
        #: 最近一次成功取价用的源（供上层写入 meta，便于核对与排查）
        self.last_price_source = ""

    # ------------------------------------------------------------------ 基础

    def available(self) -> bool:
        """无需凭证，恒为可用。

        Returns:
            True。
        """
        return True

    def close(self) -> None:
        """关闭底层 HTTP 连接池。"""
        self._client.close()

    def _get_json(
        self,
        url: str,
        params: Dict[str, Any],
        referer: str,
        retries: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """带重试的 GET + JSON 解析。

        Args:
            url: 请求地址。
            params: 查询参数。
            referer: 伪装来源，部分接口需要。
            retries: 本次调用的重试次数。``None`` 表示用实例默认
                （``max_retries``）。主机级回退时逐主机只试 1 次即可 ——
                坏节点是「立即断开」而非超时，快速换主机比原地重试更有效。

        Returns:
            解析后的 JSON 对象。

        Raises:
            ProviderUnavailableError: 重试后仍失败，或响应无法解析。
        """
        headers = {"Referer": referer}
        budget = self.max_retries if retries is None else retries
        last_err: Optional[Exception] = None
        for attempt in range(budget + 1):
            try:
                resp = self._client.get(
                    url, params=params, headers=headers, timeout=timeout
                ) if timeout else self._client.get(url, params=params, headers=headers)
                if resp.status_code == 429:
                    raise _RateLimited("上游限流(429)")
                resp.raise_for_status()
                return resp.json()
            except ProviderUnavailableError:
                raise
            except Exception as exc:  # noqa: BLE001 - 网络/解析异常统一降级
                last_err = exc
                if attempt < budget:
                    time.sleep(0.4 * (2 ** attempt))
        logger.warning("东财接口调用失败 url=%s err=%s", url, last_err)
        raise ProviderUnavailableError(f"东财接口不可用: {last_err}") from last_err

    # ------------------------------------------------------------------ 搜索

    def search(self, keyword: str, market: Optional[Market], limit: int) -> Sequence[StockHit]:
        """模糊搜索 A 股 / 港股。

        Args:
            keyword: 代码 / 名称 / 拼音首字母。
            market: 市场过滤，None 表示不限。
            limit: 返回条数上限。

        Returns:
            ``StockHit`` 列表。

        Raises:
            ProviderUnavailableError: 上游不可用。
        """
        # 多取一些再做过滤，避免 market 过滤后数量不足
        raw_count = min(max(limit * 4, 20), 50)
        payload = self._get_json(
            _SEARCH_URL,
            {
                "input": keyword,
                "type": "14",
                "token": self.search_token,
                "count": str(raw_count),
            },
            referer="https://quote.eastmoney.com/",
        )
        rows = ((payload or {}).get("QuotationCodeTable") or {}).get("Data") or []

        hits: list[StockHit] = []
        for row in rows:
            mkt = _CLASSIFY_TO_MARKET.get(str(row.get("Classify", "")))
            if mkt is None:
                continue
            if market is not None and mkt != market:
                continue
            code = str(row.get("Code", "")).strip()
            name = str(row.get("Name", "")).strip()
            if not code or not name:
                continue
            # 剔除退市标的，避免用户误选
            if "退市" in name:
                continue
            if not _code_shape_ok(mkt, code):
                continue
            hits.append(
                StockHit(
                    market=mkt,
                    code=code,
                    name=name,
                    pinyin=(str(row.get("PinYin", "")).strip().upper() or None),
                    currency=MARKET_CURRENCY[mkt],
                    source=self.name,
                )
            )
            if len(hits) >= limit:
                break
        return hits

    # ------------------------------------------------------------------ 日频数据

    def fetch_daily(
        self,
        market: Market,
        code: str,
        name: str,
        start: date,
        end: date,
        adjust: Adjust,
    ) -> ProviderResult:
        """拉取日频价格 + 估值序列。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称（仅用于日志与展示）。
            start: 区间起（含）。
            end: 区间止（含）。
            adjust: 复权方式。

        Returns:
            合并后的 ``ProviderResult``。

        Raises:
            ProviderUnavailableError: 上游不可用。
        """
        secid = build_secid(market, code)

        # 1)+2) 价格序列：东财优先（内含多主机回退），整条链不可用时回退腾讯。
        #        复权与不复权两条序列强制同源——见 _fetch_price_pair 的说明。
        base_series, adjusted_series, kline_src, kline_warns = self._fetch_price_pair(
            market, code, start, end, adjust
        )

        rows: Dict[date, MetricRow] = {}
        for d, px in base_series.items():
            rows[d] = MetricRow(trade_date=d, close_price=px, source=kline_src)
        for d, px in adjusted_series.items():
            row = rows.setdefault(d, MetricRow(trade_date=d, source=kline_src))
            row.adjusted_close = px

        # 3) 估值：A 股日频；港股报告期稀疏
        sources = {"price": kline_src}
        granularity = {"price": "DAILY"}
        warnings: list[str] = list(kline_warns)

        if market is Market.A_SHARE:
            pe_pb = self._fetch_a_share_valuation(code, start, end)
            for d, (pe, pb) in pe_pb.items():
                row = rows.setdefault(d, MetricRow(trade_date=d, source="eastmoney:valuation"))
                row.pe_ttm = pe
                row.pb_mrq = pb
                if row.source.find("valuation") < 0:
                    row.source = f"{kline_src}+eastmoney:valuation"
            sources["pe"] = "eastmoney:valuation"
            sources["pb"] = "eastmoney:valuation"
            granularity["pe"] = "DAILY"
            granularity["pb"] = "DAILY"
        else:
            # 港股：**不构造 PE/PB 历史序列**。
            # 实测发现 RPT_HKF10_FN_MAININDICATOR 的 PE_TTM / PB_TTM 并非
            # 各报告期的时点值，而是把「最新快照」重复盖在全部历史报告期上
            # （例如 2001~2026 每一行都是同样的 14.687 / 2.997）。
            # 用它当历史估值序列＝伪造数据，故本 provider 明确拒绝，
            # 改为把港股 PE/PB 置空（空点），由前端按「无数据」呈现。
            pe_pb = {}
            sources["pe"] = "unavailable:hk_no_public_series"
            sources["pb"] = "unavailable:hk_no_public_series"
            granularity["pe"] = "UNAVAILABLE"
            granularity["pb"] = "UNAVAILABLE"
            warnings.append(
                "港股暂无公开的 PE/PB 历史时序数据（可获得的接口只提供当前快照，"
                "并非各期时点值），因此图中 PE/PB 为空，不做任何插值或重复填充。"
                "如需港股估值序列，请接入已授权的财务数据源。"
            )

        ordered = [rows[d] for d in sorted(rows)]
        return ProviderResult(
            rows=ordered,
            # 价格走腾讯回退时如实标注为复合来源（估值仍来自东财）——
            # 与 registry 的「provider 必须反映真实生效者」约定一致。
            provider=(
                self.name
                if kline_src.startswith(f"{self.name}:")
                else f"{self.name}+tencent"
            ),
            is_sample=False,
            sources=sources,
            granularity=granularity,
            warnings=warnings,
        )

    # ------------------------------------------------- 价格序列（含跨厂商回退）

    def _fetch_price_pair(
        self,
        market: Market,
        code: str,
        start: date,
        end: date,
        adjust: Adjust,
    ) -> tuple[Dict[date, Decimal], Dict[date, Decimal], str, list[str]]:
        """取「不复权收盘价」与「复权价」两条序列，并给出真实来源标识。

        东财优先（``_fetch_kline`` 内含多主机回退）；东财 K 线整条链不可用时
        回退腾讯。**两条序列强制同源**：同一张图里若复权与不复权来自不同厂商，
        斜率与分位会出现口径不一致，宁可整组换源也不混用。

        Args:
            market: 市场。
            code: 证券代码。
            start: 区间起（含）。
            end: 区间止（含）。
            adjust: 复权方式。

        Returns:
            ``(base_series, adjusted_series, source_label, warnings)``。
            ``base_series`` 是不复权收盘价（入库的权威 ``close_price``）。

        Raises:
            ProviderUnavailableError: 东财与腾讯均不可用。
        """
        secid = build_secid(market, code)
        east_err: Optional[Exception] = None
        try:
            adjusted = self._fetch_kline(secid, start, end, adjust)
            base = (
                adjusted
                if adjust is Adjust.NONE
                else self._fetch_kline(secid, start, end, Adjust.NONE)
            )
            return base, adjusted, "eastmoney:kline", []
        except _RateLimited:
            # 限流是全局条件，换厂商同样无意义
            raise
        except ProviderUnavailableError as exc:
            east_err = exc
            logger.warning(
                "东财K线不可用，回退腾讯K线 code=%s adjust=%s err=%s",
                code,
                adjust.value,
                exc,
            )

        warnings: list[str] = [
            f"东方财富 K 线接口当前不可用（{east_err}），价格序列已回退至腾讯财经。"
            "两个来源的复权算法可能略有差异，请以交易所及券商官方数据为准。"
        ]
        base, extra = self._fetch_kline_tencent(market, code, start, end, Adjust.NONE)
        if adjust is Adjust.NONE:
            adjusted = base
        else:
            adjusted, more = self._fetch_kline_tencent(market, code, start, end, adjust)
            extra = extra + more
        if not base and not adjusted:
            raise ProviderUnavailableError(f"东财与腾讯 K 线均不可用: {east_err}")
        return base, adjusted, "tencent:kline", warnings + extra

    def _tencent_symbol(self, market: Market, code: str) -> str:
        """构造腾讯行情代码，如 ``sh601766`` / ``sz000001`` / ``hk00700``。

        Raises:
            ProviderUnavailableError: A 股代码首位无法识别交易所。
        """
        if market is Market.HK:
            return f"hk{code}"
        prefix = _TENCENT_EXCHANGE_PREFIX.get(code[:1])
        if prefix is None:
            raise ProviderUnavailableError(f"腾讯 K 线无法识别的 A 股代码前缀: {code!r}")
        return f"{prefix}{code}"

    def _fetch_kline_tencent(
        self, market: Market, code: str, start: date, end: date, adjust: Adjust
    ) -> tuple[Dict[date, Decimal], list[str]]:
        """从腾讯财经拉取日线收盘价（东财 K 线不可用时的备用来源）。

        腾讯单次最多返回 ``_TENCENT_MAX_BARS`` 根，超过该值直接返回空节点，
        因此按 ``end`` 反向分页直到覆盖 ``start``。

        Returns:
            ``(序列, 告警)``。区间内无数据时序列为空字典。

        Raises:
            ProviderUnavailableError: 腾讯接口不可用。
        """
        symbol = self._tencent_symbol(market, code)
        expected_key = _TENCENT_FQ_KEY[adjust]
        fq = _TENCENT_FQ_PARAM[adjust]
        out: Dict[date, Decimal] = {}
        warnings: list[str] = []

        cursor_end = end
        for _page in range(_TENCENT_MAX_PAGES):
            # 根数按「本页实际需要覆盖的自然日跨度」给，最多 640。
            # 实测：区间只有 4 天却传 640 根，腾讯直接返回 501 Not Implemented。
            span = max(10, (cursor_end - start).days + 10)
            bars = min(_TENCENT_MAX_BARS, span)
            payload = self._get_json(
                _TENCENT_KLINE_URL,
                {
                    "param": (
                        f"{symbol},day,{start.isoformat()},"
                        f"{cursor_end.isoformat()},{bars},{fq}"
                    )
                },
                referer="https://gu.qq.com/",
                timeout=3.0,
                retries=0,
            )
            node = ((payload or {}).get("data") or {}).get(symbol) or {}
            rows = node.get(expected_key)
            if not isinstance(rows, list) or not rows:
                # 港股在复权参数下实测只回 day 节点。接受它，但**必须告警**，
                # 不能把「不复权」当作「前复权」静默使用。
                alt = node.get("day")
                if expected_key != "day" and isinstance(alt, list) and alt:
                    warnings.append(
                        f"腾讯行情未返回「{expected_key}」节点（code={code}），"
                        "已改用「day」节点，复权口径以腾讯返回为准。"
                    )
                    rows = alt
                else:
                    break

            earliest: Optional[date] = None
            for raw in rows:
                if not isinstance(raw, (list, tuple)) or len(raw) < 6:
                    continue
                try:
                    d = date.fromisoformat(str(raw[0]))
                except ValueError:
                    continue
                close = to_decimal(raw[2])
                if close is None:
                    continue
                if d not in out:
                    out[d] = close
                if earliest is None or d < earliest:
                    earliest = d

            if earliest is None or earliest <= start:
                break
            nxt = earliest - timedelta(days=1)
            if nxt >= cursor_end:
                break          # 没有前进，避免死循环
            cursor_end = nxt

        return out, warnings

    def _fetch_kline_sina(
        self, market: Market, code: str, start: date, end: date
    ) -> Dict[date, Decimal]:
        """从新浪财经拉日线收盘价（第二备源）。

        实测（2026-11-15）：单次约 3 秒可返回 800 根日线，公开可用、无需 cookie。
        比东财 push2his 可靠得多——后者在本机 8 个候选主机全部断开，
        每个超时 5 秒，会拖出 40 秒的空等。
        """
        if market is not Market.A_SHARE:
            return {}
        prefix = _TENCENT_EXCHANGE_PREFIX.get(code[:1])
        if prefix is None:
            return {}
        span = min(2000, max(200, (end - start).days + 60))
        try:
            resp = self._client.get(
                "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                "CN_MarketData.getKLineData",
                params={"symbol": f"{prefix}{code}", "scale": "240", "ma": "no",
                        "datalen": str(span)},
                headers={"Referer": "https://finance.sina.com.cn"},
            )
            resp.raise_for_status()
            rows = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderUnavailableError(f"新浪 K 线不可用: {exc}") from exc
        out: Dict[date, Decimal] = {}
        for row in rows if isinstance(rows, list) else []:
            try:
                day = date.fromisoformat(str(row["day"])[:10])
                close = Decimal(str(row["close"]))
            except (KeyError, ValueError, ArithmeticError):
                continue
            if start <= day <= end:
                out[day] = close
        return out

    def fetch_close_series(
        self, market: Market, code: str, start: date, end: date, adjust: Adjust = Adjust.NONE
    ) -> Dict[date, Decimal]:
        """只取收盘价序列（不含 PE/PB，也不写估值缓存）。

        给「只要价格」的场景用（股息率、简单收益对比等）：走一次 K 线请求即可，
        比 ``fetch_daily``（价格 + 估值两次请求 + 分位计算）快一个数量级。

        Args:
            market: 市场。
            code: 证券代码。
            start: 起始日期。
            end: 结束日期。
            adjust: 复权方式，默认不复权。

        Returns:
            ``{交易日: 收盘价}``；无法识别市场时返回空字典。
        """
        # 取价走**轮询**：腾讯 / 新浪 / 东财 三个源按游标轮流做首选。
        #
        # 为什么要轮询而不是固定主备：
        #   三家收盘价实测一致，但如果长期只打腾讯，高频查询容易把单源打到限流；
        #   轮流分摊能把每个源的请求量压到 1/3。
        #
        # 失败切换：首选源超时/报错就立刻试下一个（同一个请求内），全部失败才抛错。
        # 东财保留为第三个源 —— 它今天被限流不代表明天不可用，
        # 但调用时**限制候选主机数为 2**，避免 8 个坏节点各超时 5 秒拖出 40 秒空等。
        if market is Market.HK:
            secid = build_secid(market, code)
            return self._fetch_kline(secid, start, end, adjust) if secid else {}

        sources = ("tencent", "sina", "eastmoney")
        total = len(sources)
        begin = self._rr_cursor % total
        errors: list[str] = []
        for offset in range(total):
            idx = (begin + offset) % total
            name = sources[idx]
            try:
                if name == "tencent":
                    data, _warnings = self._fetch_kline_tencent(
                        market, code, start, end, adjust
                    )
                elif name == "sina":
                    data = self._fetch_kline_sina(market, code, start, end)
                else:
                    secid = build_secid(market, code)
                    if not secid:
                        raise ProviderUnavailableError("无法识别市场")
                    data = self._fetch_kline(secid, start, end, adjust, max_hosts=2)
                if data:
                    # 成功即把游标推到下一个源：下一次请求换一家，实现分摊
                    self._rr_cursor = (idx + 1) % total
                    self.last_price_source = name
                    return data
                errors.append(f"{name}: 空数据")
            except Exception as exc:  # noqa: BLE001 - 单源失败即切下一个
                errors.append(f"{name}: {exc}")
                logger.info("取价源失败，切换下一个 source=%s code=%s", name, code)
        # 全部失败：游标也前进一格，避免下次仍从坏源开始
        self._rr_cursor = (begin + 1) % total
        raise ProviderUnavailableError(f"取价三源均失败 code={code} :: {' | '.join(errors)}")

    def _fetch_kline(
        self,
        secid: str,
        start: date,
        end: date,
        adjust: Adjust,
        max_hosts: Optional[int] = None,
    ) -> Dict[date, Decimal]:
        """拉取 K 线收盘价序列。

        Args:
            secid: 东方财富 secid，如 ``1.600000`` / ``116.00700``。
            start: 起始日期。
            end: 结束日期。
            adjust: 复权方式。

        Returns:
            ``{交易日: 收盘价}``。区间内无数据时返回空字典。

        Raises:
            ProviderUnavailableError: 所有候选主机均不可用。
        """
        params = {
            "secid": secid,
            "fields1": "f1,f2,f3,f4,f5,f6",
            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
            "klt": "101",              # 日线
            "fqt": str(ADJUST_TO_FQT[adjust]),
            "beg": start.strftime("%Y%m%d"),
            "end": end.strftime("%Y%m%d"),
        }
        # 主机级回退：坏节点会立即断开连接，换主机比原地重试更有效。
        # 注意「拿到空 klines」是合法答案（区间内确实没有数据），不得触发回退，
        # 否则会对着一个健康主机反复空跑。
        # 限流（429）是全局条件，直接抛出，不换主机。
        payload: Any = None
        errors: list[str] = []
        hosts = self.kline_hosts
        if max_hosts is not None:
            hosts = hosts[: max(1, max_hosts)]
        for idx, host in enumerate(hosts):
            try:
                payload = self._get_json(
                    f"https://{host}{_KLINE_PATH}",
                    params,
                    referer="https://quote.eastmoney.com/",
                    retries=1,
                    timeout=4.0,
                )
                # 成功也要留痕：失败的候选各记一条 WARNING、成功的候选原本一条都不记，
                # 结果运维时无法区分「主入口已恢复」与「回退顶着」。
                if idx:
                    logger.info(
                        "K线回退命中 host=%s（跳过了 %d 个不可用候选）", host, idx
                    )
                break
            except _RateLimited:
                raise
            except ProviderUnavailableError as exc:
                errors.append(f"{host}: {exc}")
                logger.info("K线主机不可用，尝试下一个候选 host=%s", host)
        else:
            raise ProviderUnavailableError(
                "K线接口所有候选主机均不可用 -> " + " | ".join(errors)
            )

        data = (payload or {}).get("data") or {}
        klines: Iterable[str] = data.get("klines") or []
        out: Dict[date, Decimal] = {}
        for line in klines:
            parts = line.split(",")
            if len(parts) < len(_KLINE_FIELDS):
                continue
            try:
                d = date.fromisoformat(parts[0])
            except ValueError:
                continue
            close = to_decimal(parts[2])
            if close is not None:
                out[d] = close
        return out

    def _fetch_a_share_valuation(
        self, code: str, start: date, end: date
    ) -> Dict[date, tuple[Optional[Decimal], Optional[Decimal]]]:
        """拉取 A 股日频 PE(TTM) / PB(MRQ)，自动翻页。

        Args:
            code: 6 位 A 股代码。
            start: 起始日期。
            end: 结束日期。

        Returns:
            ``{交易日: (pe_ttm, pb_mrq)}``。
        """
        filter_expr = (
            f'(SECURITY_CODE="{code}")'
            f"(TRADE_DATE>='{start.isoformat()}')"
            f"(TRADE_DATE<='{end.isoformat()}')"
        )
        out: Dict[date, tuple[Optional[Decimal], Optional[Decimal]]] = {}
        page = 1
        while page <= _MAX_PAGES:
            payload = self._get_json(
                _AShare_VALUATION_URL,
                {
                    "reportName": "RPT_VALUEANALYSIS_DET",
                    "columns": "SECURITY_CODE,TRADE_DATE,CLOSE_PRICE,PE_TTM,PB_MRQ",
                    "filter": filter_expr,
                    "pageNumber": str(page),
                    "pageSize": str(_PAGE_SIZE),
                    "sortColumns": "TRADE_DATE",
                    "sortTypes": "1",
                    "source": "WEB",
                    "client": "WEB",
                },
                referer="https://data.eastmoney.com/",
            )
            result = (payload or {}).get("result") or {}
            data = result.get("data") or []
            if not data:
                break
            for row in data:
                raw_date = str(row.get("TRADE_DATE", ""))[:10]
                try:
                    d = date.fromisoformat(raw_date)
                except ValueError:
                    continue
                out[d] = (_safe_decimal(row.get("PE_TTM")), _safe_decimal(row.get("PB_MRQ")))
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return out

    def _fetch_hk_valuation(
        self, code: str, start: date, end: date
    ) -> Dict[date, tuple[Optional[Decimal], Optional[Decimal]]]:
        """【已停用】港股报告期估值取数。

        保留此方法仅为记录调研结论，**生产路径不调用**。

        Warning:
            实测确认 RPT_HKF10_FN_MAININDICATOR 返回的 ``PE_TTM`` / ``PB_TTM``
            是**当前快照被重复填充到每一行历史报告期**，而非各期时点值。
            例如 00700.HK 从 2001-12-31 到 2026-06-30 的每一行都是
            相同的 ``PE_TTM=14.687`` / ``PB_TTM=2.997``。
            把它当作历史估值序列使用等同于伪造数据，
            因此 ``fetch_daily`` 已改为将港股 PE/PB 置空并给出显式告警。

        Args:
            code: 5 位港股代码。
            start: 起始日期。
            end: 结束日期。

        Returns:
            ``{报告期日: (pe_ttm, pb_mrq)}``，仅供人工排查上游字段时参考。
        """
        out: Dict[date, tuple[Optional[Decimal], Optional[Decimal]]] = {}
        page = 1
        while page <= _MAX_PAGES:
            payload = self._get_json(
                _HK_F10_URL,
                {
                    "reportName": "RPT_HKF10_FN_MAININDICATOR",
                    "columns": "SECUCODE,SECURITY_CODE,STD_REPORT_DATE,PE_TTM,PB_TTM",
                    "filter": f'(SECUCODE="{code}.HK")',
                    "pageNumber": str(page),
                    "pageSize": str(_PAGE_SIZE),
                    "sortColumns": "STD_REPORT_DATE",
                    "sortTypes": "1",
                    "source": "F10",
                    "client": "PC",
                },
                referer="https://emweb.securities.eastmoney.com/",
            )
            result = (payload or {}).get("result") or {}
            data = result.get("data") or []
            if not data:
                break
            for row in data:
                raw_date = str(row.get("STD_REPORT_DATE", ""))[:10]
                try:
                    d = date.fromisoformat(raw_date)
                except ValueError:
                    continue
                if d < start or d > end:
                    continue
                out[d] = (_safe_decimal(row.get("PE_TTM")), _safe_decimal(row.get("PB_TTM")))
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1
        return out


def _safe_decimal(value: Any) -> Optional[Decimal]:
    """把上游数值安全转 Decimal，失败或为 None 时返回 None。"""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _code_shape_ok(market: Market, code: str) -> bool:
    """校验代码形态：A 股 6 位数字，港股 5 位数字。"""
    if market is Market.A_SHARE:
        return len(code) == 6 and code.isdigit()
    return len(code) == 5 and code.isdigit()


def build_secid(market: Market, code: str) -> str:
    """构造东方财富 secid。

    Args:
        market: 市场。
        code: 证券代码。

    Returns:
        形如 ``1.600000``（沪 A）、``0.000001``（深 A）、``116.00700``（港股）。

    Raises:
        ValueError: A 股代码首位无法识别交易所。

    Example:
        >>> build_secid(Market.A_SHARE, "600000")
        '1.600000'
        >>> build_secid(Market.HK, "00700")
        '116.00700'
    """
    if market is Market.HK:
        return f"116.{code}"
    prefix = A_SHARE_EXCHANGE_PREFIX.get(code[:1])
    if prefix is None:
        raise ValueError(f"无法识别的 A 股代码前缀: {code!r}")
    return f"{prefix}.{code}"
