"""内置示例数据 Provider。

用途: 在无网络 / 上游不可用 / 单元测试场景下提供**明确标注为示例**的数据。
模块: datasource.sample
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: 标准库, app.datasource.base

强制规则（合规）:
    - 本 provider 产出的**每一个数**都是合成的，不是真实行情。
    - ``is_sample=True`` 会一路透传到接口响应与前端角标，UI 必须显示「示例数据」。
    - 生成过程确定性：相同 (code, date) 恒得相同结果，便于测试断言与复现。
    - 严禁把本 provider 的结果当作真实数据对外披露。
"""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Optional, Sequence, Tuple

from app.datasource.base import MetricRow, ProviderResult, StockHit
from app.domain.enums import Adjust, Market
from app.domain.valuation import to_decimal

#: 内置示例标的（名称取自公开常识，价格与估值均为合成数据）
_SAMPLE_UNIVERSE: Tuple[Tuple[Market, str, str, str], ...] = (
    (Market.A_SHARE, "600519", "贵州茅台", "GZMT"),
    (Market.A_SHARE, "600036", "招商银行", "ZSYH"),
    (Market.A_SHARE, "000776", "广发证券", "GFZQ"),
    (Market.A_SHARE, "000001", "平安银行", "PAYH"),
    (Market.A_SHARE, "002594", "比亚迪", "BYD"),
    (Market.A_SHARE, "300750", "宁德时代", "NDSD"),
    (Market.A_SHARE, "601318", "中国平安", "ZGPA"),
    (Market.A_SHARE, "688981", "中芯国际", "ZXGJ"),
    (Market.HK, "00700", "腾讯控股", "TXKG"),
    (Market.HK, "00939", "建设银行", "JSYH"),
    (Market.HK, "09988", "阿里巴巴-W", "ALBBW"),
    (Market.HK, "03690", "美团-W", "MTW"),
)

#: 各标的的合成基准价（仅用于让示例曲线量级合理）
_BASE_PRICE: Dict[str, Decimal] = {
    "600519": Decimal("1650.00"),
    "600036": Decimal("38.50"),
    "000776": Decimal("15.20"),
    "000001": Decimal("11.30"),
    "002594": Decimal("245.00"),
    "300750": Decimal("182.00"),
    "601318": Decimal("52.40"),
    "688981": Decimal("78.60"),
    "00700": Decimal("420.000"),
    "00939": Decimal("6.850"),
    "09988": Decimal("118.000"),
    "03690": Decimal("132.000"),
}

_CENT = Decimal("0.01")
_MILLI = Decimal("0.001")


class SampleProvider:
    """确定性示例数据源。

    数据由 ``hashlib.sha256`` 派生的伪随机游走生成，
    全程 Decimal 运算，不引入 float。

    Example:
        >>> p = SampleProvider()
        >>> hits = p.search("腾讯", None, 5)
        >>> hits[0].code
        '00700'
    """

    name = "sample"
    license_note = (
        "内置合成示例数据，非真实行情，无任何投资参考价值。"
        "仅用于离线演示、前端联调与自动化测试。"
    )

    def available(self) -> bool:
        """示例数据源始终可用。

        Returns:
            True。
        """
        return True

    # ------------------------------------------------------------------ 搜索

    def search(self, keyword: str, market: Optional[Market], limit: int) -> Sequence[StockHit]:
        """在内置池中按代码 / 名称 / 拼音首字母匹配。

        Args:
            keyword: 关键字（大小写不敏感）。
            market: 市场过滤。
            limit: 返回上限。

        Returns:
            命中的 ``StockHit`` 列表，代码精确匹配优先。
        """
        kw = keyword.strip().upper()
        hits: list[StockHit] = []

        def _match(mkt: Market, code: str, name: str, py: str) -> int:
            """返回匹配优先级：0=代码精确 1=代码前缀 2=名称包含 3=拼音前缀。-1 表示不匹配。"""
            if code == kw:
                return 0
            if code.startswith(kw):
                return 1
            if kw in name.upper():
                return 2
            if py.startswith(kw):
                return 3
            return -1

        ranked: list[tuple[int, int, StockHit]] = []
        for idx, (mkt, code, name, py) in enumerate(_SAMPLE_UNIVERSE):
            if market is not None and mkt != market:
                continue
            score = _match(mkt, code, name, py)
            if score < 0:
                continue
            ranked.append((score, idx, StockHit(
                market=mkt, code=code, name=name, pinyin=py,
                currency="CNY" if mkt is Market.A_SHARE else "HKD",
                source=self.name,
            )))
        ranked.sort(key=lambda t: (t[0], t[1]))
        hits = [t[2] for t in ranked[:limit]]
        return hits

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
        """按自然日生成合成序列（跳过周末，不模拟节假日）。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称。
            start: 区间起（含）。
            end: 区间止（含）。
            adjust: 复权方式；示例数据对 NONE/QFQ 返回同一序列，HFQ 做等比放大，
                以体现「不同复权口径数值不同」的接口形态。

        Returns:
            标记 ``is_sample=True`` 的 ``ProviderResult``。
        """
        base = _BASE_PRICE.get(code, Decimal("50.00"))
        rows: list[MetricRow] = []
        cur = start
        prev_price = base
        while cur <= end:
            if cur.weekday() < 5:  # 仅工作日
                drift = _pseudo_unit(code, cur, "ret")          # [-1, 1)
                step = (drift * Decimal("0.018")).quantize(Decimal("0.000001"))
                price = (prev_price * (Decimal("1") + step))
                quantum = _MILLI if market is Market.HK else _CENT
                price = price.quantize(quantum, rounding=ROUND_HALF_UP)
                if price <= Decimal("0"):
                    price = quantum
                prev_price = price

                # 合成估值：保持恒为正，避免出现负 PB 这类不合常识的示例值
                # PE ∈ [3, 21)，PB ∈ [0.6, 2.4)
                pe_unit = _pseudo_unit(code, cur, "pe")
                pb_unit = _pseudo_unit(code, cur, "pb")
                pe = (Decimal("12") + pe_unit * Decimal("9")).quantize(_CENT, rounding=ROUND_HALF_UP)
                pb = (Decimal("1.5") + pb_unit * Decimal("0.9")).quantize(_CENT, rounding=ROUND_HALF_UP)

                adjusted = price
                if adjust is Adjust.HFQ:
                    adjusted = (price * Decimal("1.15")).quantize(quantum, rounding=ROUND_HALF_UP)

                rows.append(MetricRow(
                    trade_date=cur,
                    close_price=price,
                    adjusted_close=adjusted,
                    pe_ttm=pe,
                    pb_mrq=pb,
                    source="sample",
                    is_sample=True,
                ))
            cur += timedelta(days=1)

        return ProviderResult(
            rows=rows,
            provider=self.name,
            is_sample=True,
            sources={"price": "sample", "pe": "sample", "pb": "sample"},
            granularity={"price": "DAILY", "pe": "DAILY", "pb": "DAILY"},
            warnings=["当前展示的是内置示例数据，非真实行情，请勿用于任何投资判断。"],
        )


def _pseudo_unit(code: str, day: date, salt: str) -> Decimal:
    """由 (代码, 日期, 盐) 派生一个确定性的 [-1, 1) 区间 Decimal。

    Args:
        code: 证券代码。
        day: 日期。
        salt: 用途区分（``ret`` / ``pe`` / ``pb``）。

    Returns:
        ``[-1, 1)`` 区间的 Decimal，精度 6 位。

    Example:
        >>> _pseudo_unit("600519", date(2024, 1, 2), "pe") == _pseudo_unit("600519", date(2024, 1, 2), "pe")
        True
    """
    seed = f"{code}|{day.isoformat()}|{salt}".encode("utf-8")
    digest = hashlib.sha256(seed).hexdigest()[:12]
    raw = int(digest, 16)                       # [0, 16^12)
    scale = Decimal(16 ** 12)
    return (Decimal(raw) / scale * Decimal("2") - Decimal("1")).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )
