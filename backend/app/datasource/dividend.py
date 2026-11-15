"""分红数据源：已实施的现金分红（用于计算股息率）。

模块: datasource.dividend
作者: WorkBuddy
创建/更新时间: 2026-11-15

数据源: 东方财富 ``RPT_SHAREBONUS_DET``（分红送配详情）。
    实测字段（2026-11-15）:
        PRETAX_BONUS_RMB  每 10 股税前派息（元）—— 除以 10 得到每股分红
        EX_DIVIDEND_DATE  除权除息日
        REPORT_DATE       报告期（年报 12-31 / 中报 06-30），**按它归集年度**
        ASSIGN_PROGRESS   方案进度，只取「实施分配」
        BONUS_IT_RATIO    送转股比例（不计入股息率，股息率只看现金）

为什么必须带 REPORT_DATE:
    只按除息日滚动求和会把两个年度的分红加在一起（平安银行 2025-06-12 的例子），
    表现为股息率尖峰。按报告期归集年度才是正确口径。

口径提醒:
    用「税前」派息，所以算出来的股息率是**税前股息率**，实际到手要按持股期限扣税。
    这一点必须在页面上写明，否则用户会拿它和税后收益直接比。
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

import httpx

from app.datasource.base import ProviderUnavailableError
from app.domain.dividend import DividendEvent

logger = logging.getLogger(__name__)

DIVIDEND_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_PAGE_SIZE = 100


class DividendDataProvider:
    """分红数据源。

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

    def fetch_events(self, code: str, limit: int = 40) -> List[DividendEvent]:
        """取某只股票已实施的现金分红（按除息日升序）。

        Args:
            code: 6 位证券代码。
            limit: 最多取多少条（一次分红算一条，10 年通常不超过 25 条）。

        Returns:
            ``DividendEvent`` 列表；无分红记录返回空列表（不是错误）。

        Raises:
            ProviderUnavailableError: 上游不可用。
        """
        params = {
            "reportName": "RPT_SHAREBONUS_DET",
            "columns": "ALL",
            "pageNumber": "1",
            "pageSize": str(min(_PAGE_SIZE, max(1, limit))),
            "filter": f'(SECURITY_CODE="{code}")',
            "sortColumns": "EX_DIVIDEND_DATE",
            "sortTypes": "-1",
        }
        last = ""
        payload: Optional[dict] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._http().get(DIVIDEND_URL, params=params)
                resp.raise_for_status()
                payload = resp.json()
                break
            except (httpx.HTTPError, ValueError) as exc:
                last = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    time.sleep(0.6 * (attempt + 1))
        if payload is None:
            raise ProviderUnavailableError(f"分红数据源暂不可用（{last}）")

        rows = ((payload.get("result") or {}).get("data")) or []
        events: List[DividendEvent] = []
        seen: set = set()
        today = date.today()
        for row in rows:
            progress = str(row.get("ASSIGN_PROGRESS") or "")
            if progress and "实施" not in progress:
                continue  # 只有预案/股东大会通过的，钱还没到账
            raw_date = row.get("EX_DIVIDEND_DATE")
            raw_bonus = row.get("PRETAX_BONUS_RMB")
            raw_report = row.get("REPORT_DATE")
            if not isinstance(raw_date, str) or not isinstance(raw_bonus, (int, float)):
                continue
            if not isinstance(raw_report, str):
                continue  # 没有报告期就无法归集年度，宁可丢弃也不猜
            try:
                ex_date = datetime.strptime(raw_date[:10], "%Y-%m-%d").date()
                report_date = datetime.strptime(raw_report[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
            if ex_date > today:
                continue  # 还没除息，不算已实施
            per_share = round(float(raw_bonus) / 10.0, 6)  # 每 10 股 -> 每股
            if per_share <= 0:
                continue
            key = (ex_date, per_share, report_date)
            if key in seen:
                continue
            seen.add(key)
            events.append(
                DividendEvent(
                    ex_date=ex_date,
                    per_share=Decimal(str(per_share)),
                    report_date=report_date,
                )
            )
        events.sort(key=lambda e: e.ex_date)
        return events
