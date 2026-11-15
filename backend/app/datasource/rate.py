"""市场利率数据源：国债到期收益率 + SHIBOR。

模块: datasource.rate
作者: WorkBuddy
创建/更新时间: 2026-11-15

数据源（均为 2026-11-15 实测可用）:
    1. **国债到期收益率**：东方财富 ``RPTA_WEB_TREASURYYIELD``（中美国债收益率）。
       返回 13 个字段，中国部分 4 个期限。字段与期限的对应关系**不是猜的**：
       把 2026-11-13 的取值（1.2319 / 1.3307 / 1.6123 / 2.0595）与公开的中债国债
       收益率曲线（2Y 1.238 / 5Y 1.393 / 10Y 1.672 / 30Y 2.100）对照，
       四者差值均匀落在 1~6bp（日期差异），而按 1/2/5/10 假设则差值从 1.5bp
       扩大到 39bp，明显不成立 —— 因此判定为 **2 年 / 5 年 / 10 年 / 30 年**。
       ⚠ 中国 1 年期、3 年期该接口不提供，**不做插值、不拿别的期限冒充**。
    2. **SHIBOR**：东方财富 ``RPT_IMP_INTRESTRATEN``，``REPORT_PERIOD`` 字段直接带
       期限文字（隔夜 O/N、1周 1W、2周 2W、1月 1M、3月 3M、6月 6M、9月 9M、1年 1Y），
       期限无需推断。这是银行间**市场利率**，不是央行政策利率，页面必须如实标注。

为什么不用中债官网 / 中国货币网:
    实测（2026-11-15）：中债 ``yield.chinabond.com.cn/cbweb-mn/yc/searchYc`` 各种参数组合
    都返回空数组 ``[]``；中国货币网的收益率接口路径已 404；东财中美国债页面有滑块验证码。
    免费可得且稳定的只有上面两个东财报表。

口径:
    - 国债收益率单位为百分数（如 1.6123 表示 1.6123%）；
    - SHIBOR 同为百分数；
    - 缺失值为 ``None``，不补 0、不前向填充。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Dict, List, Optional, Sequence

import httpx

from app.datasource.base import ProviderUnavailableError

logger = logging.getLogger(__name__)

TREASURY_URL = "https://datacenter.eastmoney.com/api/data/get"
SHIBOR_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

#: 东财字段 -> 期限（年）。依据见模块文档，勿随意改动。
TREASURY_FIELDS: Dict[str, str] = {
    "EMM00588704": "2Y",
    "EMM00166462": "5Y",
    "EMM00166466": "10Y",
    "EMM00166469": "30Y",
}

#: 页面上展示的国债期限顺序
TREASURY_TENORS: Sequence[str] = ("2Y", "5Y", "10Y", "30Y")
TREASURY_LABELS: Dict[str, str] = {
    "2Y": "2年期国债", "5Y": "5年期国债", "10Y": "10年期国债", "30Y": "30年期国债",
}

#: SHIBOR 期限 -> 展示名（顺序即展示顺序）
SHIBOR_TENORS: Sequence[str] = ("ON", "1W", "1M", "3M", "6M", "1Y")
SHIBOR_LABELS: Dict[str, str] = {
    "ON": "隔夜 SHIBOR", "1W": "1周 SHIBOR", "2W": "2周 SHIBOR",
    "1M": "1月 SHIBOR", "3M": "3月 SHIBOR", "6M": "6月 SHIBOR",
    "9M": "9月 SHIBOR", "1Y": "1年 SHIBOR",
}
#: 上游 REPORT_PERIOD 文字 -> 内部期限码
_PERIOD_MAP: Dict[str, str] = {
    "隔夜(O/N)": "ON", "1周(1W)": "1W", "2周(2W)": "2W", "1月(1M)": "1M",
    "3月(3M)": "3M", "6月(6M)": "6M", "9月(9M)": "9M", "1年(1Y)": "1Y",
}


@dataclass(frozen=True)
class RateSeries:
    """一条利率序列。

    Attributes:
        key: 期限码（2Y / 10Y / ON / 1W ...）。
        label: 展示名。
        points: ``(日期, 利率百分数)`` 升序；缺失日不出现。
    """

    key: str
    label: str
    points: List[tuple]


class RateDataProvider:
    """市场利率数据源。

    Args:
        timeout: 单次请求超时。
        max_retries: 重试次数。
    """

    def __init__(self, timeout: float = 20.0, max_retries: int = 2) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self._client: Optional[httpx.Client] = None
        self._headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
            ),
            "Referer": "https://data.eastmoney.com/",
            "Accept": "application/json, text/plain, */*",
        }

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout, headers=self._headers, follow_redirects=True
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def available(self) -> bool:
        return True

    def _get(self, url: str, params: Dict[str, str]) -> dict:
        last = ""
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._http().get(url, params=params)
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                last = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    time.sleep(0.6 * (attempt + 1))
        raise ProviderUnavailableError(f"利率数据源暂不可用（{last}）")

    def fetch_treasury(self, rows: int = 3000) -> List[RateSeries]:
        """取国债到期收益率序列（2/5/10/30 年）。

        Args:
            rows: 最多取多少条日度记录（3000 ≈ 12 年交易日）。

        Returns:
            4 条 ``RateSeries``（升序）；上游无数据时返回空列表。
        """
        # 上游 ps 上限实测为 500（传 1000/2000 仍只回 500 条），必须翻页
        data: List[dict] = []
        page_size = 500
        pages = max(1, min(12, (rows + page_size - 1) // page_size))
        for page in range(1, pages + 1):
            payload = self._get(
                TREASURY_URL,
                {
                    "type": "RPTA_WEB_TREASURYYIELD",
                    "sty": "ALL",
                    "st": "SOLAR_DATE",
                    "sr": "-1",
                    "p": str(page),
                    "ps": str(page_size),
                },
            )
            chunk = ((payload.get("result") or {}).get("data")) or []
            data.extend(chunk)
            if len(chunk) < page_size:
                break
        if page > 1:
            logger.info("国债收益率分页取数 pages=%d rows=%d", page, len(data))
        buckets: Dict[str, List[tuple]] = {k: [] for k in TREASURY_FIELDS.values()}
        for row in data:
            raw_date = row.get("SOLAR_DATE")
            if not isinstance(raw_date, str):
                continue
            try:
                day = datetime.strptime(raw_date[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            for field, tenor in TREASURY_FIELDS.items():
                value = row.get(field)
                if isinstance(value, (int, float)):
                    buckets[tenor].append((day, float(value)))
        out = [
            RateSeries(key=tenor, label=TREASURY_LABELS[tenor],
                       points=sorted(buckets[tenor]))
            for tenor in TREASURY_TENORS
        ]
        return [s for s in out if s.points]

    def fetch_shibor(self, rows: int = 3000) -> List[RateSeries]:
        """取 SHIBOR 各期限序列（隔夜 / 1周 / ... / 1年）。

        Returns:
            ``RateSeries`` 列表（按 :data:`SHIBOR_TENORS` 顺序）；无数据时为空。
        """
        # 同一张表混了三种利率（SHIBOR / 银行间拆借 / 其他），必须靠
        # CURRENCY + MARKET 过滤；不过滤会把 2.5% 的旧口径混进 1.3% 的 SHIBOR 里。
        flt = '(CURRENCY="Shibor人民币")(MARKET="上海银行同业拆借市场")'
        data: List[dict] = []
        page_size = 500
        pages = max(1, min(12, (rows + page_size - 1) // page_size))
        for page in range(1, pages + 1):
            payload = self._get(
                SHIBOR_URL,
                {
                    "reportName": "RPT_IMP_INTRESTRATEN",
                    "columns": "ALL",
                    "pageNumber": str(page),
                    "pageSize": str(page_size),
                    "sortColumns": "REPORT_DATE",
                    "sortTypes": "-1",
                    "filter": flt,
                },
            )
            chunk = ((payload.get("result") or {}).get("data")) or []
            data.extend(chunk)
            if len(chunk) < page_size:
                break
        buckets: Dict[str, List[tuple]] = {}
        for row in data:
            period = _PERIOD_MAP.get(str(row.get("REPORT_PERIOD") or "").strip())
            if period is None:
                continue
            raw_date = row.get("REPORT_DATE")
            value = row.get("IR_RATE")
            if not isinstance(raw_date, str) or not isinstance(value, (int, float)):
                continue
            try:
                day = datetime.strptime(raw_date[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            buckets.setdefault(period, []).append((day, float(value)))
        out = [
            RateSeries(key=k, label=SHIBOR_LABELS[k], points=sorted(v))
            for k, v in buckets.items() if v
        ]
        order = {k: i for i, k in enumerate(SHIBOR_TENORS)}
        return sorted(out, key=lambda s: order.get(s.key, 99))


def align_to_days(series: RateSeries, days: Sequence[date]) -> Dict[date, Optional[float]]:
    """把一条利率序列对齐到给定交易日：取**当日或之前最近一次**的值。

    利率是低频数据（国债日度、SHIBOR 日度，但节假日缺失），
    用「最近一次已知值」是行业通行做法（不是前向填充造数据，
    而是承认「那天市场用的是上一个收盘价」）。日期早于序列起点时为 ``None``。
    """
    out: Dict[date, Optional[float]] = {}
    if not series.points:
        return {d: None for d in days}
    idx = 0
    current: Optional[float] = None
    points = series.points
    for day in sorted(days):
        while idx < len(points) and points[idx][0] <= day:
            current = points[idx][1]
            idx += 1
        out[day] = current
    return out
