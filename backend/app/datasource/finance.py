"""财务数据源：东方财富 F10「主要财务指标」。

模块: datasource.finance
作者: WorkBuddy
创建/更新时间: 2026-11-15

为什么用这一个接口而不是三表（利润表/资产负债表/现金流量表）:
    1. 实测（2026-11-15）东财 F10 的三表 JSON 接口 ``lrbAjaxNew`` /
       ``zcfzbAjaxNew`` / ``xjllbAjaxNew`` 已返回 302（改版），
       而 ``RPT_F10_FINANCE_MAINFINADATA`` 仍稳定返回，且**单表 165 个字段**。
    2. 这一张表就同时包含：通用成长/盈利/偿债/运营指标，
       以及**银行**（不良率、拨备覆盖率、资本充足率、存贷比）、
       **保险**（已赚保费、赔付支出、退保率、偿付能力）、
       **证券**（净资本、经纪/自营/承销/两融风险资本）的专属字段。
    3. 表里自带 ``ORG_TYPE``（通用 / 银行 / 保险 / 证券），
       可直接用于「不同行业展示不同指标」，不必再单独拉行业分类接口。

数据真实性:
    - 所有数值原样透传，不做任何换算、插值或补零；
    - 缺失字段一律 ``None``，由上层渲染成「—」；
    - 同时返回 ``REPORT_DATE`` / ``REPORT_DATE_NAME`` / ``NOTICE_DATE``，
      前端必须展示报告期与公告日，便于核对。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

from app.datasource.base import ProviderUnavailableError

logger = logging.getLogger(__name__)

SECURITIES_BASE = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
REPORT_NAME = "RPT_F10_FINANCE_MAINFINADATA"


@dataclass(frozen=True)
class FinanceRawRow:
    """一期财务指标的原始记录（字段名与上游一致）。"""

    report_date: datetime
    report_name: str
    notice_date: Optional[datetime]
    currency: str
    org_type: str
    values: Dict[str, Any]


def build_secucode(market: str, code: str) -> Optional[str]:
    """把 ``(market, code)`` 转成东财的 SECUCODE，如 ``600519.SH``。

    Args:
        market: ``SH`` / ``SZ`` / ``BJ`` / ``HK``。
        code: 6 位数字代码。

    Returns:
        SECUCODE；港股与无法判定的市场返回 ``None``（该接口只覆盖 A 股）。
    """
    if market == "HK":
        return None
    if market == "SH":
        return f"{code}.SH"
    if market == "SZ":
        return f"{code}.SZ"
    if market == "BJ":
        return f"{code}.BJ"
    # 兜底：按代码前缀猜市场（上游偶尔给空 market）
    if code.startswith(("60", "68", "90")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "20")):
        return f"{code}.SZ"
    if code.startswith(("8", "4")):
        return f"{code}.BJ"
    return None


class FinanceDataProvider:
    """财务指标数据源。

    Args:
        timeout: 单次请求超时（秒）。
        max_retries: 失败重试次数。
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

    def fetch_main_indicators(self, secucode: str, periods: int = 12) -> List[FinanceRawRow]:
        """取一家公司最近若干期主要财务指标（按报告期倒序）。

        Args:
            secucode: ``600519.SH`` 形式。
            periods: 期数（1~40）。季报一年 4 期，12 期≈近 3 年。

        Returns:
            ``FinanceRawRow`` 列表；上游无数据时返回空列表。

        Raises:
            ProviderUnavailableError: 重试后仍无法取到数据。
        """
        params = {
            "reportName": REPORT_NAME,
            "columns": "ALL",
            "filter": f'(SECUCODE="{secucode}")',
            "pageNumber": "1",
            "pageSize": str(max(1, min(40, periods))),
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "source": "HSF10",
            "client": "PC",
        }
        last_error: Optional[str] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._http().get(SECURITIES_BASE, params=params)
                resp.raise_for_status()
                payload = resp.json()
                result = payload.get("result") or {}
                rows = result.get("data") or []
                return [parse_row(row) for row in rows]
            except (httpx.HTTPError, ValueError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    time.sleep(0.6 * (attempt + 1))
        raise ProviderUnavailableError(
            f"财务指标数据源暂不可用（{last_error or 'unknown'}）"
        )

    @staticmethod
    def _parse(row: Dict[str, Any]) -> FinanceRawRow:
        """兼容旧调用：等同模块级 :func:`parse_row`。"""
        return parse_row(row)


def parse_row(row: Dict[str, Any]) -> FinanceRawRow:
    """把一条上游记录解析成 ``FinanceRawRow``（供缓存反序列化复用）。"""

    def _dt(key: str) -> Optional[datetime]:
        value = row.get(key)
        if not isinstance(value, str) or not value:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(value[:19], fmt)
            except ValueError:
                continue
        return None

    report_date = _dt("REPORT_DATE")
    if report_date is None:
        raise ValueError("财务记录缺少 REPORT_DATE")
    return FinanceRawRow(
        report_date=report_date,
        report_name=str(row.get("REPORT_DATE_NAME") or ""),
        notice_date=_dt("NOTICE_DATE"),
        currency=str(row.get("CURRENCY") or "CNY"),
        org_type=str(row.get("ORG_TYPE") or "通用"),
        values=row,
    )
