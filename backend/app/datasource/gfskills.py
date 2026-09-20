"""广发证券 GF Skills Provider（官方授权数据源，需 API Key）。

用途: 作为**首选合规数据源**接入广发证券 GF Skills 接口。
模块: datasource.gfskills
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: httpx, app.datasource.base

前置条件:
    环境变量 ``GF_SKILLS_APIKEY`` 必须已配置；申请地址
    http://hd.gf.com.cn/skills-market 。
    未配置时 ``available()`` 返回 False，注册表会自动跳过本 provider。

已验证的接口契约（2026-09-15 于本机验证）:
    POST https://mcp-api.gf.com.cn/gf-skills/skills/mcp/call
    Header: Authorization: Bearer ${GF_SKILLS_APIKEY}
    Body:   {"service_name": ..., "tool_name": ..., "args": {...}}
    无 Key 时返回 ``{"message":"token is required"}``。

**当前能力边界（重要，勿臆造）**:
    已确认的 service/tool 组合为：
        - ``quant / common_basic_post``       -> 市值、PE、PB、行业均值、估值百分位（**当前快照**）
        - ``wechat_f10 / f10_basic_post``     -> 公司基础信息（F10）
    这两个接口均**不提供历史日频时间序列**。因此本 provider 在未确认
    到可用的历史序列接口之前，``fetch_daily`` 会明确抛出
    ``ProviderUnavailableError``，**不会返回任何编造的数据**。
    注册表据此自动下沉到下一个 provider。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Optional, Sequence

import httpx

from app.datasource.base import (
    MetricRow,
    ProviderResult,
    ProviderUnavailableError,
    StockHit,
)
from app.domain.enums import MARKET_CURRENCY, Adjust, Market

logger = logging.getLogger(__name__)

GF_SKILLS_ENDPOINT = "https://mcp-api.gf.com.cn/gf-skills/skills/mcp/call"


class GfSkillsProvider:
    """广发证券 GF Skills 接口实现。

    Args:
        apikey: 明文 API Key（由配置层从 SecretStr 解出后传入，不落日志）。
        timeout: 请求超时（秒）。
        client: 可注入的 httpx.Client（测试用）。

    Example:
        >>> p = GfSkillsProvider(apikey="")
        >>> p.available()
        False
    """

    name = "gfskills"
    license_note = (
        "广发证券 GF Skills API（需授权 Key，控制台申请）。"
        "为已授权商用数据源，覆盖证券代码检索、公司简况与估值快照。"
    )

    def __init__(
        self,
        apikey: str = "",
        timeout: float = 12.0,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self._apikey = (apikey or "").strip()
        self.timeout = timeout
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=True)

    # ------------------------------------------------------------------ 基础

    def available(self) -> bool:
        """是否已配置 API Key。

        Returns:
            True 表示密钥存在，可发起调用。
        """
        return bool(self._apikey)

    def close(self) -> None:
        """关闭底层连接池。"""
        self._client.close()

    def _call(self, service_name: str, tool_name: str, args: Dict[str, Any]) -> Any:
        """调用 GF Skills 统一入口。

        Args:
            service_name: 服务名，如 ``quant``。
            tool_name: 工具名，如 ``common_basic_post``。
            args: 业务参数。

        Returns:
            上游 ``data`` 段。

        Raises:
            ProviderUnavailableError: 未配置 Key、鉴权失败、限流或上游异常。
        """
        if not self.available():
            raise ProviderUnavailableError("未配置 GF_SKILLS_APIKEY，广发数据源不可用")
        try:
            resp = self._client.post(
                GF_SKILLS_ENDPOINT,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._apikey}",
                },
                json={"service_name": service_name, "tool_name": tool_name, "args": args},
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailableError(f"广发接口网络异常: {exc}") from exc

        if resp.status_code == 429:
            raise ProviderUnavailableError("广发接口限流(429)")
        if resp.status_code == 401:
            raise ProviderUnavailableError("广发接口鉴权失败(401)，请检查 GF_SKILLS_APIKEY")
        if resp.status_code >= 400:
            raise ProviderUnavailableError(f"广发接口返回 {resp.status_code}")
        try:
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            raise ProviderUnavailableError(f"广发接口响应无法解析: {exc}") from exc
        # 上游可能以 200 + message 表达鉴权失败
        if isinstance(payload, dict) and payload.get("message") == "token is required":
            raise ProviderUnavailableError("广发接口要求有效 token")
        return payload

    # ------------------------------------------------------------------ 搜索

    def search(self, keyword: str, market: Optional[Market], limit: int) -> Sequence[StockHit]:
        """通过 MCP 的证券代码检索能力搜索。

        说明: 广发侧搜索返回项不含拼音字段，``pinyin`` 置空；
        接口返回条数较多且无相关度排序，此处按「A股优先、代码精确优先」重排。

        Args:
            keyword: 关键字。
            market: 市场过滤。
            limit: 返回上限。

        Returns:
            ``StockHit`` 列表，最多 ``limit`` 条。

        Raises:
            ProviderUnavailableError: 数据源不可用。
        """
        payload = self._call("gf_skills", "secucode_search_get", {"keyword": keyword})
        rows = (payload or {}).get("data") or []
        kw = keyword.strip().upper()
        ranked: list[tuple[int, int, StockHit]] = []
        for idx, row in enumerate(rows):
            secu_code = str(row.get("secuCode", ""))
            secu_name = str(row.get("secuName", ""))
            secu_type = str(row.get("secuType", ""))
            if "." not in secu_code:
                continue
            code, suffix = secu_code.split(".", 1)
            if suffix in ("SH", "SZ", "BJ"):
                mkt = Market.A_SHARE
            elif suffix == "HK":
                mkt = Market.HK
            else:
                continue
            if secu_type not in ("A股", "港股"):
                continue
            if market is not None and mkt != market:
                continue
            if "退市" in secu_name:
                continue
            score = 0 if code == kw else (1 if secu_name.upper().startswith(kw) else 2)
            ranked.append((score, idx, StockHit(
                market=mkt, code=code, name=secu_name, pinyin=None,
                currency=MARKET_CURRENCY[mkt], source=self.name,
                listed_date=str(row.get("listedDate") or "") or None,
            )))
        ranked.sort(key=lambda t: (t[0], t[1]))
        return [t[2] for t in ranked[:limit]]

    # ------------------------------------------------------------------ 日频

    def fetch_daily(
        self,
        market: Market,
        code: str,
        name: str,
        start: date,
        end: date,
        adjust: Adjust,
    ) -> ProviderResult:
        """拉取历史日频序列。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。

        Raises:
            ProviderUnavailableError: **当前恒抛出**。

        Note:
            经实测，GF Skills 现有 service/tool 组合（``quant/common_basic_post``、
            ``wechat_f10/f10_basic_post``）只提供**当前快照**与 F10 基础信息，
            不提供历史日频时间序列，且快照接口亦无复权口径参数。
            在未与数据方确认到可用的历史行情接口之前，
            本方法**拒绝返回任何合成/近似数据**，直接抛出异常，
            由注册表下沉到下一个 provider。
            待确认接口后，在此实现真实调用即可，上层无需改动。
        """
        if not self.available():
            raise ProviderUnavailableError("未配置 GF_SKILLS_APIKEY，广发数据源不可用")
        raise ProviderUnavailableError(
            "广发 GF Skills 当前未提供历史日频行情/估值时间序列接口，"
            "无法满足本图表的区间序列需求；已自动降级到下一数据源。"
        )
