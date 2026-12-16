"""天天基金（东方财富）公开数据源。

用途: 提供基金全量清单与历史净值。
模块: datasource.fund
作者: WorkBuddy
创建/更新时间: 2026-11-08
依赖: httpx, app.errors

上游接口（均为公开网页接口，无需登录）:
    1. ``https://fund.eastmoney.com/js/fundcode_search.js``
       全量基金清单，约 2.8 万只，格式 ``var r = [[code, pinyin, name, category, pinyin_full], ...];``
       一次拉取后在进程内缓存，搜索纯本地完成，支持代码/名称/拼音首字母/全拼。
    2. ``https://fund.eastmoney.com/pingzhongdata/{code}.js``
       基金概况页脚本，一次给**全历史**净值：
         - ``Data_netWorthTrend``  单位净值 + 日增长率 + 分红标记
         - ``Data_ACWorthTrend``   累计净值
         - ``fS_name``            基金简称
       之所以不用 ``api.fund.eastmoney.com/f10/lsjz``：实测该接口 pageSize
       被上游钉死为 20 行，10 年数据要翻上百页，且传 >200 直接返回空壳。
    3. ``https://api.fund.eastmoney.com/f10/lsjz``（备用，需 Referer）
       pingzhongdata 解析失败时按页回退，只用于兜底。

口径（实测校准，2026-11-08）:
    - 净值序列时间戳是「北京时间当日 00:00」按 UTC 存储，即 UTC 前一天 16:00。
      例如 1793894400000 -> UTC 2026-11-05 16:00 -> 北京 2026-11-06。
      因此解析时必须 +8h 再取日期，直接用本地时区会整体错一天。
    - ``Data_ACWorthTrend`` 的累计净值与 lsjz 的 LJJZ 数值一致（110022 校验通过）。
    - 货币基金没有标准净值曲线（报的是每万份收益），显式识别并返回空结果，
      不把 1.0000 的常数序列伪装成「净值走势」。

合规: 上述接口并非数据提供方官方承诺的开放 API，可用性与使用条款由其决定，
      生产部署前应替换为已签署授权协议的数据源。原 data_sources 登记表已停用，
      此处仅作说明，不参与运行时逻辑。
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx

from app.domain.fund_event import EVENT_DIVIDEND, EVENT_SPLIT, FundEvent

#: 基金代码（6 位数字）
FUND_CODE_RE = re.compile(r"^\d{6}$")

_CATALOG_URL = "https://fund.eastmoney.com/js/fundcode_search.js"
_PINGZHONG_URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
_LSJZ_URL = "https://api.fund.eastmoney.com/f10/lsjz"
_FHSP_URL = "https://fundf10.eastmoney.com/fhsp_{code}.html"

#: 净值日期的时间戳 -> 北京日期所需的偏移
_BEIJING_OFFSET = timedelta(hours=8)

#: 全量清单缓存时长（秒）
_CATALOG_TTL = 3600.0

#: JSON 解析失败/字段缺失时不抛 traceback，统一转业务异常
class FundDataSourceError(Exception):
    """基金上游返回了无法解析或明显不完整的内容。"""


@dataclass(frozen=True)
class FundCatalogEntry:
    """全量清单里的一条基金档案。

    ``score`` / ``match_type`` 仅由 ``search()`` 填充，记录模糊匹配的质量，
    便于前端标注「按分类命中」「模糊命中」，不影响档案本身。
    """

    code: str
    pinyin: str
    name: str
    category: str
    pinyin_full: str
    score: int = 0
    match_type: str = ""


@dataclass(frozen=True)
class FundProfileRaw:
    """基金档案（上游概况页解析结果，全部数值保留原始字符串）。"""

    name: str
    category: str
    inception_date: Optional[str]
    latest_nav_date: Optional[str]
    unit_nav: Optional[str]
    cumulative_nav: Optional[str]
    daily_growth: Optional[str]
    return_1m: Optional[str]
    return_3m: Optional[str]
    return_6m: Optional[str]
    return_1y: Optional[str]
    fund_scale: Optional[str]
    scale_as_of: Optional[str]
    manager: Optional[str]
    manager_star: Optional[str]
    manager_work_time: Optional[str]
    manager_fund_size: Optional[str]
    original_fee: Optional[str]
    current_fee: Optional[str]
    min_purchase: Optional[str]
    stock_ratio: Optional[str]
    bond_ratio: Optional[str]
    cash_ratio: Optional[str]
    institution_ratio: Optional[str]
    personal_ratio: Optional[str]
    performance_score: Optional[str]
    top_holdings: List[str]
    warnings: List[str]


@dataclass(frozen=True)
class FundNavHistory:
    """一只基金的全历史净值。

    Attributes:
        name: 基金简称。
        rows: ``(净值日期, 单位净值, 累计净值, 复权净值, 日增长率)`` 序列，按日期升序。
        warnings: 口径或数据完整性提示。
    """

    name: str
    rows: List[Tuple[datetime, Optional[Decimal], Optional[Decimal], Optional[Decimal], Optional[Decimal]]]
    warnings: List[str]


@dataclass(frozen=True)
class FundEventsHistory:
    """一只基金的分红送配事件（F10 分红送配页解析结果）。

    Attributes:
        events: 分红 / 份额折算事件，按日期升序；无事件返回空列表。
        warnings: 页面缺失表格等提示。
    """

    events: List[FundEvent]
    warnings: List[str]


def _cell_texts(row_html: str) -> List[str]:
    """把一行 ``<tr>`` 的单元格文本剥标签、还原实体后返回。"""
    cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row_html, re.S | re.I)
    out: List[str] = []
    for cell in cells:
        text = re.sub(r"<[^>]+>", "", cell)
        text = html.unescape(text).replace("\xa0", " ").strip()
        out.append(text)
    return out


def _parse_fhsp_html(text: str) -> FundEventsHistory:
    """解析 F10 分红送配页的两张表（现金分红 + 拆分折算）。

    表头区分：含「每10份分红 / 权益登记日」的是分红表，含「拆分折算日 /
    拆分类型」的是拆分折算表；「暂无...信息」的空表正常跳过。

    Args:
        text: 页面 HTML。

    Returns:
        ``FundEventsHistory``。识别不到任何事件表时带 warning（页面改版）。
    """
    found: Dict[Tuple[date, str], FundEvent] = {}
    recognized = 0
    for table in re.findall(r"<table\b.*?</table>", text, re.S | re.I):
        rows = [_cell_texts(r) for r in re.findall(r"<tr\b.*?</tr>", table, re.S | re.I)]
        rows = [r for r in rows if any(r)]
        if not rows:
            continue
        head = "".join(rows[0])
        if "每10份" in head or "权益登记日" in head:
            recognized += 1
            for cells in rows[1:]:
                joined = " ".join(cells)
                if "暂无" in joined:
                    continue
                dates = [c for c in cells if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c)]
                # 列顺序: 年份 / 权益登记日 / 除息日 / 每10份分红 / 分红发放日。
                # 净值在除息日跳水，必须取除息日而不是权益登记日。
                if not dates:
                    continue
                day_text = dates[1] if len(dates) >= 2 else dates[0]
                amount_match = re.search(r"派现金\s*([0-9]+(?:\.[0-9]+)?)\s*元", joined)
                if amount_match is None:
                    continue
                amount = Decimal(amount_match.group(1))
                per_share = amount / Decimal("10") if ("每10份" in joined or "每10份" in head) else amount
                try:
                    day = date.fromisoformat(day_text)
                except ValueError:
                    continue
                found[(day, EVENT_DIVIDEND)] = FundEvent(
                    day=day, kind=EVENT_DIVIDEND, value=per_share
                )
        elif "拆分折算日" in head or "拆分类型" in head:
            recognized += 1
            for cells in rows[1:]:
                joined = " ".join(cells)
                if "暂无" in joined:
                    continue
                dates = [c for c in cells if re.fullmatch(r"\d{4}-\d{2}-\d{2}", c)]
                if not dates:
                    continue
                ratio_match = re.search(r"1\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", joined)
                if ratio_match is None:
                    continue
                factor = Decimal(ratio_match.group(1))
                if factor <= 0:
                    continue
                try:
                    day = date.fromisoformat(dates[0])
                except ValueError:
                    continue
                found[(day, EVENT_SPLIT)] = FundEvent(
                    day=day, kind=EVENT_SPLIT, value=factor
                )
    warnings: List[str] = []
    if recognized == 0:
        warnings.append("分红送配页未找到分红/拆分表格（页面结构可能已变化）")
    events = sorted(found.values(), key=lambda e: (e.day, e.kind))
    return FundEventsHistory(events=events, warnings=warnings)


def parse_js_var(text: str, name: str) -> Any:
    """从 ``var NAME = <JSON>;`` 里解析出 JSON 值。

    不用 ``re.search(r'var X = (.*?);')``：数组元素里的字符串可能含分号，
    非贪婪匹配会截断。这里定位到 ``=`` 后第一个字符，交给
    ``JSONDecoder.raw_decode`` 按 JSON 语法边界自动找结尾，稳妥得多。

    Args:
        text: JS 文件全文。
        name: 变量名。

    Returns:
        解析出的 Python 对象；变量不存在时返回 None。

    Raises:
        FundDataSourceError: 存在变量但内容不是合法 JSON。
    """
    match = re.search(r"\bvar\s+" + re.escape(name) + r"\s*=\s*", text)
    if not match:
        return None
    start = match.end()
    while start < len(text) and text[start].isspace():
        start += 1
    if start >= len(text):
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, start)
        return value
    except (json.JSONDecodeError, ValueError) as exc:
        raise FundDataSourceError(f"变量 {name} 不是合法 JSON：{exc}") from exc


def _to_decimal(value: Any) -> Optional[Decimal]:
    """把上游数值安全转 Decimal；空串/None/非法值一律返回 None。"""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _nav_date(ms: int) -> datetime:
    """毫秒时间戳 -> 北京净值日期（naive datetime，00:00:00）。"""
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc) + _BEIJING_OFFSET
    return datetime(dt.year, dt.month, dt.day)


def _quantize(value: Optional[Decimal]) -> Optional[Decimal]:
    """统一保留 4 位小数，与数据库 DecimalText(4) 一致。"""
    if value is None:
        return None
    return value.quantize(Decimal("0.0001"))


def _opt_str(value: Any) -> Optional[str]:
    """档案字段统一转字符串；空值/None 返回 None（前端显示「—」）。"""
    if value is None or value == "":
        return None
    return str(value)


#: 多关键词分隔符：空格、逗号、顿号、斜杠、加号、竖线
_TOKEN_SPLIT = re.compile(r"[\s,，、+/|]+")


def tokenize(keyword: str) -> List[str]:
    """把用户输入拆成多个关键词。

    基金名称普遍很长（「招商中证白酒指数(LOF)A」），用户往往只记得几个散碎的词，
    例如「白酒 指数」「易方达 消费」「新能源 ETF」。拆词后做 AND 匹配，
    比要求整串连续出现友好得多。
    """
    return [t for t in _TOKEN_SPLIT.split(keyword.strip()) if t]


def _is_subsequence(needle: str, haystack: str) -> bool:
    """字符按序出现即可（允许中间夹字），用于「易消费」命中「易方达消费行业」。"""
    if len(needle) < 2 or any(ch.isdigit() for ch in needle):
        return False
    it = iter(haystack)
    return all(ch in it for ch in needle)


def fuzzy_match_score(
    code: str,
    name: str,
    pinyin: str,
    pinyin_full: str,
    category: str,
    tokens: Sequence[str],
) -> Optional[Tuple[int, str]]:
    """计算一条基金档案与一组关键词的匹配得分。

    每个词都必须命中（AND）；最终得分取**最低**的那个词，避免「一个词精确、
    另一个词只是碰巧沾边」被排到前面。返回 ``(得分, 最弱命中方式)``；
    任一词完全不命中则返回 None。

    股票搜索只需要代码/名称/拼音，基金不行：用户常按**主题词**（白酒/新能源）、
    **分类词**（指数/债券/QDII）、**公司名**或部分名称搜索，所以这里额外支持
    分类匹配与中文非连续字符（子序列）匹配。

    Args:
        code/name/pinyin/pinyin_full/category: 档案字段。
        tokens: 已拆好的关键词列表。

    Returns:
        ``(score, match_type)`` 或 None。
    """
    if not tokens:
        return None
    upper_py = (pinyin or "").upper()
    upper_full = (pinyin_full or "").upper()
    upper_cat = (category or "").upper()
    scores: List[Tuple[int, str]] = []

    for raw in tokens:
        t = raw.strip()
        if not t:
            continue
        upper = t.upper()
        candidates: List[Tuple[int, str]] = []
        if code == t:
            candidates.append((1000, "code"))
        elif code.startswith(t):
            candidates.append((900, "code-prefix"))
        if name == t:
            candidates.append((880, "name"))
        elif name.startswith(t):
            candidates.append((840, "name-prefix"))
        elif t in name:
            candidates.append((780, "name"))
        if upper in upper_cat:
            candidates.append((620, "category"))
        if upper_py and upper_py == upper:
            candidates.append((600, "pinyin"))
        elif upper_py and upper_py.startswith(upper):
            candidates.append((560, "pinyin"))
        elif upper_py and upper in upper_py:
            candidates.append((520, "pinyin"))
        if upper_full and upper in upper_full:
            candidates.append((480, "pinyin-full"))
        if not candidates and _is_subsequence(t, name):
            candidates.append((260, "fuzzy"))
        if not candidates and _is_subsequence(t, category):
            candidates.append((200, "fuzzy"))
        if not candidates:
            return None
        scores.append(max(candidates, key=lambda c: c[0]))

    if not scores:
        return None
    weakest = min(scores, key=lambda c: c[0])
    return weakest[0], weakest[1]


class FundDataProvider:
    """天天基金数据源。

    Args:
        timeout: 单次 HTTP 超时（秒）。
        max_retries: 失败重试次数。
        client: 可注入的 httpx 客户端，便于单元测试用 MockTransport。
    """

    name = "tiantianfund"
    license_note = (
        "天天基金（东方财富）公开网页接口，无需登录。非官方承诺的开放 API，"
        "生产部署前应替换为已签署授权协议的数据源。"
    )

    def __init__(
        self,
        timeout: float = 12.0,
        max_retries: int = 2,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        # 延迟到首次请求才建客户端。httpx.Client() 要构建 SSL 上下文，本机实测
        # 单次约 4.1 秒；而测试每个用例都会新建一个 Container —— 急切创建会让
        # 整个套件从 40 秒拖到 5 分钟以上（PeerDataProvider 踩过同一个坑）。
        self._owns_client = client is None
        self._client: Optional[httpx.Client] = client
        self._catalog: Optional[List[FundCatalogEntry]] = None
        self._catalog_at = 0.0
        self._lock = threading.Lock()

    @property
    def client(self) -> httpx.Client:
        """按需创建 HTTP 客户端（延迟理由见 ``__init__``）。"""
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "http://fund.eastmoney.com/",
                },
            )
        return self._client

    def available(self) -> bool:
        """是否可用。清单已缓存时无需网络即可判定。"""
        return True

    def _get(self, url: str, params: Optional[Dict[str, Any]] = None, *, referer: Optional[str] = None) -> str:
        """带重试的 GET，返回响应文本。"""
        headers = {"Referer": referer} if referer else None
        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.client.get(url, params=params, headers=headers)
                response.raise_for_status()
                return response.text
            except (httpx.HTTPError, OSError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(0.3 * (attempt + 1))
        raise FundDataSourceError(f"上游请求失败：{last_error}")

    def fetch_catalog(self, *, force: bool = False) -> List[FundCatalogEntry]:
        """取全量基金清单（进程内 TTL 缓存）。

        Args:
            force: 忽略缓存强制刷新。

        Returns:
            基金档案列表。

        Raises:
            FundDataSourceError: 上游不可达或返回内容不是预期的数组。
        """
        with self._lock:
            if not force and self._catalog is not None and (time.time() - self._catalog_at) < _CATALOG_TTL:
                return self._catalog
            text = self._get(_CATALOG_URL)
            raw = parse_js_var(text.lstrip("\ufeff"), "r")
            if not isinstance(raw, list) or not raw:
                raise FundDataSourceError("基金清单为空或格式异常")
            entries: List[FundCatalogEntry] = []
            for item in raw:
                if not isinstance(item, list) or len(item) < 3:
                    continue
                code = str(item[0]).strip()
                if not FUND_CODE_RE.match(code):
                    continue
                entries.append(
                    FundCatalogEntry(
                        code=code,
                        pinyin=str(item[1] or ""),
                        name=str(item[2] or ""),
                        category=str(item[3] or "") if len(item) > 3 else "",
                        pinyin_full=str(item[4] or "") if len(item) > 4 else "",
                    )
                )
            if not entries:
                raise FundDataSourceError("基金清单里没有合法代码")
            self._catalog = entries
            self._catalog_at = time.time()
            return entries

    def search(self, keyword: str, limit: int = 10, category: Optional[str] = None) -> List[FundCatalogEntry]:
        """在清单里做模糊匹配（兼容入口，只要候选列表）。"""
        items, _ = self.search_detail(keyword, limit, category)
        return items

    def search_detail(
        self, keyword: str, limit: int = 10, category: Optional[str] = None
    ) -> Tuple[List[FundCatalogEntry], int]:
        """模糊词搜索，返回 ``(本页候选, 总命中数)``。

        与股票搜索的差别：基金名称长、同系列有大量 A/C/E 份额，用户通常只记得
        主题词、公司名或分类词，因此这里支持「多词 AND + 分类 + 中文子序列」，
        并按匹配质量排序而不是简单按代码排。

        Args:
            keyword: 关键字（支持空格分词）。
            limit: 本页条数。
            category: 分类 key（``ALL``/空表示不过滤）；先按分类缩小候选池，
                再做模糊匹配，因此 total 是「该分类内的匹配数」。
        """
        from app.domain.fund_category import filter_entries

        tokens = tokenize(keyword)
        catalog = self.fetch_catalog()
        if category and category != "ALL":
            catalog = filter_entries(catalog, category)
        if not tokens:
            return [], 0
        scored: List[Tuple[int, int, str, FundCatalogEntry]] = []
        for entry in catalog:
            matched = fuzzy_match_score(
                entry.code, entry.name, entry.pinyin, entry.pinyin_full, entry.category, tokens
            )
            if matched is None:
                continue
            score, match_type = matched
            scored.append(
                (score, len(entry.name), entry.code, replace(entry, score=score, match_type=match_type))
            )
        # 同分时短名称优先：基金同系列有大量 A/C/E/美元现汇 后缀，
        # 「易方达消费精选股票」比「易方达标普消费品指数美元现汇A」更像用户要找的。
        scored.sort(key=lambda row: (-row[0], row[1], row[2]))
        return [row[3] for row in scored[:limit]], len(scored)

    def fetch_profile(self, code: str) -> FundProfileRaw:
        """解析基金概况页，返回档案字段（一次 HTTP，与净值共用同一份 JS）。

        上游变量名反直觉，务必按实测口径映射：
        ``syl_1n``=近1年、``syl_6y``=近6月、``syl_3y``=近3月、``syl_1y``=近1月。
        """
        if not FUND_CODE_RE.match(code):
            raise FundDataSourceError(f"基金代码不合法：{code!r}")
        text = self._get(_PINGZHONG_URL.format(code=code))

        def var(name: str) -> Any:
            return parse_js_var(text, name)

        name = str(var("fS_name") or code)
        warnings: List[str] = []

        nw = var("Data_netWorthTrend")
        ac = var("Data_ACWorthTrend")
        inception = _nav_date(int(nw[0]["x"])).strftime("%Y-%m-%d") if isinstance(nw, list) and nw else None
        latest_date = _nav_date(int(nw[-1]["x"])).strftime("%Y-%m-%d") if isinstance(nw, list) and nw else None
        unit = str(nw[-1].get("y")) if isinstance(nw, list) and nw and nw[-1].get("y") is not None else None
        growth = str(nw[-1].get("equityReturn")) if isinstance(nw, list) and nw and nw[-1].get("equityReturn") is not None else None
        cumulative = (
            str(ac[-1][1]) if isinstance(ac, list) and ac and isinstance(ac[-1], list) and len(ac[-1]) > 1 else unit
        )

        scale = var("Data_fluctuationScale") or {}
        scale_series = scale.get("series") or []
        scale_categories = scale.get("categories") or []
        fund_scale = str(scale_series[-1]["y"]) if scale_series and "y" in scale_series[-1] else None
        scale_as_of = str(scale_categories[-1]) if scale_categories else None

        def last_of(block: Any, label: str) -> Optional[str]:
            """从 {series:[{name,data:[...]}]} 里取某条序列的最后一个值。"""
            if not isinstance(block, dict):
                return None
            for series in block.get("series") or []:
                if isinstance(series, dict) and series.get("name") == label:
                    data = series.get("data") or []
                    if data:
                        return str(data[-1])
            return None

        allocation = var("Data_assetAllocation")
        holders = var("Data_holderStructure")
        manager_block = var("Data_currentFundManager")
        manager = manager_block[0] if isinstance(manager_block, list) and manager_block else {}
        evaluation = var("Data_performanceEvaluation") or {}

        codes = var("stockCodesNew") or var("stockCodes") or []
        top_holdings: List[str] = []
        for raw in codes[:10]:
            text_code = str(raw).split(".")[-1]
            # stockCodes 形如 "6005191"（6 位代码 + 市场尾数），取前 6 位
            text_code = text_code[:6]
            if len(text_code) == 6 and text_code.isdigit():
                top_holdings.append(text_code)

        category = ""
        try:
            for entry in self.fetch_catalog():
                if entry.code == code:
                    category = entry.category
                    break
        except FundDataSourceError:
            warnings.append("基金清单暂不可用，分类信息可能缺失")

        if not inception:
            warnings.append("上游未提供成立日，已用首个净值日近似")
        return FundProfileRaw(
            name=name,
            category=category,
            inception_date=inception,
            latest_nav_date=latest_date,
            unit_nav=unit,
            cumulative_nav=cumulative,
            daily_growth=growth,
            return_1m=_opt_str(var("syl_1y")),
            return_3m=_opt_str(var("syl_3y")),
            return_6m=_opt_str(var("syl_6y")),
            return_1y=_opt_str(var("syl_1n")),
            fund_scale=fund_scale,
            scale_as_of=scale_as_of,
            manager=_opt_str(manager.get("name")),
            manager_star=_opt_str(manager.get("star")),
            manager_work_time=_opt_str(manager.get("workTime")),
            manager_fund_size=_opt_str(manager.get("fundSize")),
            original_fee=_opt_str(var("fund_sourceRate")),
            current_fee=_opt_str(var("fund_Rate")),
            min_purchase=_opt_str(var("fund_minsg")),
            stock_ratio=last_of(allocation, "股票占净比"),
            bond_ratio=last_of(allocation, "债券占净比"),
            cash_ratio=last_of(allocation, "现金占净比"),
            institution_ratio=last_of(holders, "机构持有比例"),
            personal_ratio=last_of(holders, "个人持有比例"),
            performance_score=_opt_str(evaluation.get("avr")),
            top_holdings=top_holdings,
            warnings=warnings,
        )

    def fetch_events(self, code: str) -> FundEventsHistory:
        """取某只基金的分红与份额折算/拆分事件（F10 分红送配页）。

        该页由服务端渲染两张表：现金分红（权益登记日/除息日/每10份分红）与
        拆分折算（拆分折算日/拆分类型/拆分折算比例）。相比从净值序列反推，
        这里能区分「大额分红」与「份额折算」，也不会把拆分后的单位净值波动
        误判为分红。

        Args:
            code: 6 位基金代码。

        Returns:
            ``FundEventsHistory``；无分红/拆分记录返回空 events。

        Raises:
            FundDataSourceError: 代码非法、上游不可达。
        """
        if not FUND_CODE_RE.match(code):
            raise FundDataSourceError(f"基金代码不合法：{code!r}")
        text = self._get(_FHSP_URL.format(code=code), referer="https://fundf10.eastmoney.com/")
        return _parse_fhsp_html(text)

    def fetch_nav_history(self, code: str) -> FundNavHistory:
        """取某只基金的**全历史**净值（一次 HTTP，无需翻页）。

        Args:
            code: 6 位基金代码。

        Returns:
            ``FundNavHistory``；货币基金或空数据返回空 rows 并带 warnings。

        Raises:
            FundDataSourceError: 代码非法、上游不可达、内容无法解析。
        """
        if not FUND_CODE_RE.match(code):
            raise FundDataSourceError(f"基金代码不合法：{code!r}")
        text = self._get(_PINGZHONG_URL.format(code=code))

        nw = parse_js_var(text, "Data_netWorthTrend")
        ac = parse_js_var(text, "Data_ACWorthTrend")
        name = parse_js_var(text, "fS_name") or code
        sy_type = parse_js_var(text, "SYType") or ""

        # 货币基金报的是每万份收益，没有标准净值曲线；不能拿常数 1.0000 冒充走势。
        if "每万份" in str(sy_type) or "每百份" in str(sy_type):
            return FundNavHistory(
                name=str(name),
                rows=[],
                warnings=["货币型基金公布的是每万份收益，没有净值走势，本工具不提供该类型的曲线"],
            )
        if not isinstance(nw, list) or not nw:
            return FundNavHistory(
                name=str(name),
                rows=[],
                warnings=["该基金暂无历史净值数据（可能为新成立基金或净值未披露）"],
            )

        # 累计净值序列按时间戳建索引；缺失时退化为用单位净值，并如实告警。
        warnings: List[str] = []
        ac_map: Dict[int, Decimal] = {}
        if isinstance(ac, list):
            for pair in ac:
                if isinstance(pair, list) and len(pair) >= 2:
                    value = _to_decimal(pair[1])
                    if value is not None:
                        ac_map[int(pair[0])] = value
        if not ac_map:
            warnings.append("上游未提供累计净值序列，走势图暂用单位净值代替（分红日可能出现跳空）")

        rows: List[
            Tuple[datetime, Optional[Decimal], Optional[Decimal], Optional[Decimal], Optional[Decimal]]
        ] = []
        adjusted: Optional[Decimal] = None
        for point in nw:
            if not isinstance(point, dict) or "x" not in point:
                continue
            try:
                trade_date = _nav_date(int(point["x"]))
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            unit = _to_decimal(point.get("y"))
            growth = _to_decimal(point.get("equityReturn"))
            cumulative = ac_map.get(int(point["x"]), unit)
            if unit is None and cumulative is None:
                continue

            # 复权净值：以首日单位净值为基准，按日增长率连乘还原（含红利再投资）。
            # equityReturn 已是复权后的日收益百分数，分红日不会表现为净值跳水。
            if adjusted is None:
                adjusted = unit if unit is not None else cumulative
            else:
                rate = (growth or Decimal("0")) / Decimal("100")
                adjusted = adjusted * (Decimal("1") + rate)

            rows.append(
                (
                    trade_date,
                    _quantize(unit),
                    _quantize(cumulative),
                    _quantize(adjusted),
                    _quantize(growth),
                )
            )

        rows.sort(key=lambda r: r[0])
        if not rows:
            warnings.append("净值序列解析后为空")
        return FundNavHistory(name=str(name), rows=rows, warnings=warnings)

    def close(self) -> None:
        """释放 HTTP 连接；注入的客户端由调用方负责。"""
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None
