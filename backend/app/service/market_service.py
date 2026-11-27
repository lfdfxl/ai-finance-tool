"""大盘数据业务逻辑。

用途: 把数据源的原始行情组装成「大盘数据」视图需要的结构：
      指数卡片（格式化字符串）+ 选中指数分时 + 近 N 日日线 + 横向汇总。
模块: service.market
作者: WorkBuddy
创建/更新时间: 2026-11-27
依赖: app.datasource.market, app.dto.market

设计说明:
    - 格式化统一在这里做，DTO 只承载结果 —— 前端拿到就能直接渲染，不做运算；
    - 涨跌方向（up/down/flat）也在这里判定，避免前端各自比较出现不一致；
    - 成交额/成交量的单位换算只做一次（元 → 亿元、手 → 亿手），
      前端不再乘除，避免量级错误在多个地方重复出现；
    - 大盘数据**不落库**：当日快照几分钟就失效，落库没有回看价值，
      与行情/财报那种"以后还要用"的序列不同。
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional

from app.datasource.market import (
    DEFAULT_CODE,
    INDEXES,
    MarketDataProvider,
    MarketDataSourceError,
)
from app.dto.market import (
    DailyBar,
    DailySeries,
    IntradayPoint,
    IntradaySeries,
    MarketIndexItem,
    MarketMeta,
    MarketOverview,
    MarketSummary,
)

logger = logging.getLogger(__name__)

_DISCLAIMER = "大盘数据来自公开行情接口，可能延迟或存在缺失，仅供参考，不构成投资建议。"

#: 单次返回的日线根数上限（前端图表再长就看不清了）
MAX_DAYS = 250
MIN_DAYS = 20


def _fmt(value: Optional[Decimal], digits: int = 2, signed: bool = False) -> str:
    """把 Decimal 格式化成固定小数位的字符串；None 统一给 ``-``。

    Args:
        value: 原始数值。
        digits: 小数位。
        signed: 正数是否补 ``+``（涨跌额需要）。
    """
    if value is None:
        return "-"
    quantum = Decimal(1).scaleb(-digits)
    text = f"{value.quantize(quantum, rounding=ROUND_HALF_UP):.{digits}f}"
    if signed and value > 0:
        text = "+" + text
    return text


def _to_float(value: Optional[Decimal], digits: int = 2) -> Optional[float]:
    """Decimal → float（图表用），保留指定小数位。"""
    if value is None:
        return None
    quantum = Decimal(1).scaleb(-digits)
    return float(value.quantize(quantum, rounding=ROUND_HALF_UP))


def _direction(change_pct: Optional[Decimal]) -> str:
    """涨跌方向。缺失时按平盘处理，不猜。"""
    if change_pct is None:
        return "flat"
    if change_pct > 0:
        return "up"
    if change_pct < 0:
        return "down"
    return "flat"


def _in_yi(value: Optional[Decimal]) -> str:
    """元 → 亿元（两位小数）。"""
    if value is None:
        return "-"
    return _fmt(value / Decimal("100000000"), 2)


class MarketService:
    """大盘数据组装。

    Args:
        provider: 大盘行情数据源。
    """

    def __init__(self, provider: MarketDataProvider) -> None:
        self.provider = provider

    def overview(self, code: str = DEFAULT_CODE, days: int = 60) -> MarketOverview:
        """组装大盘概览。

        Args:
            code: 选中指数代码（须在 ``INDEXES`` 中）。
            days: 日线根数，会被夹到 ``[MIN_DAYS, MAX_DAYS]``。

        Raises:
            MarketDataSourceError: 上游不可用；由控制器转成 503。
        """
        selected = code if code in INDEXES else DEFAULT_CODE
        days = max(MIN_DAYS, min(int(days), MAX_DAYS))

        quotes = self.provider.fetch_quotes()
        trade_date, pre_close, points = self.provider.fetch_intraday(selected)

        # 日线属于"锦上添花"：拿不到时页面仍应展示当日快照与分时，
        # 只在 meta.warnings 里如实说明，不把整页打成 503。
        warnings: List[str] = []
        try:
            bars = self.provider.fetch_daily(selected, days)
        except MarketDataSourceError as exc:
            logger.warning("大盘日线不可用，已降级 code=%s err=%s", selected, exc)
            bars = []
            warnings.append("近 %d 日日线暂不可用（上游未响应），当日快照与分时不受影响" % days)

        items: List[MarketIndexItem] = []
        for quote in quotes:
            amplitude: Optional[Decimal] = None
            if quote.high is not None and quote.low is not None and quote.pre_close:
                amplitude = (quote.high - quote.low) / quote.pre_close * Decimal(100)
            items.append(
                MarketIndexItem(
                    code=quote.code,
                    name=quote.name,
                    price=_fmt(quote.price),
                    change=_fmt(quote.change, signed=True),
                    changePct=_fmt(quote.change_pct, signed=True),
                    open=_fmt(quote.open),
                    high=_fmt(quote.high),
                    low=_fmt(quote.low),
                    preClose=_fmt(quote.pre_close),
                    amplitude=_fmt(amplitude),
                    volume=_fmt(
                        quote.volume / Decimal("100000000") if quote.volume is not None else None
                    ),
                    amount=_in_yi(quote.amount),
                    direction=_direction(quote.change_pct),
                )
            )

        summary = self._summary(quotes)

        return MarketOverview(
            selected=selected,
            indexes=items,
            intraday=IntradaySeries(
                date=trade_date,
                preClose=_to_float(pre_close),
                points=[
                    IntradayPoint(
                        time=p.time,
                        price=float(p.price),
                        avgPrice=_to_float(p.avg_price),
                        volume=_to_float(p.volume, 0),
                    )
                    for p in points
                ],
            ),
            daily=DailySeries(
                days=days,
                bars=[
                    DailyBar(
                        date=b.trade_date,
                        open=float(b.open or b.close or 0),
                        close=float(b.close or b.open or 0),
                        high=float(b.high or b.close or 0),
                        low=float(b.low or b.close or 0),
                        volume=_to_float(
                            b.volume / Decimal("100000000") if b.volume is not None else None
                        ),
                    )
                    for b in bars
                ],
            ),
            summary=summary,
            meta=MarketMeta(
                asOf=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                tradeDate=trade_date,
                source=self.provider.name,
                cacheTtlSeconds=20,
                isSample=False,
                warnings=warnings,
                disclaimer=_DISCLAIMER,
            ),
        )

    def _summary(self, quotes) -> MarketSummary:
        """按返回的指数做横向汇总（不是全市场涨跌家数，口径要说清楚）。"""
        up = down = flat = 0
        total = Decimal(0)
        leader = None
        laggard = None
        best: Optional[Decimal] = None
        worst: Optional[Decimal] = None

        for quote in quotes:
            direction = _direction(quote.change_pct)
            if direction == "up":
                up += 1
            elif direction == "down":
                down += 1
            else:
                flat += 1

            if quote.amount is not None:
                total += quote.amount

            pct = quote.change_pct
            if pct is None:
                continue
            if best is None or pct > best:
                best, leader = pct, quote.code
            if worst is None or pct < worst:
                worst, laggard = pct, quote.code

        return MarketSummary(
            upCount=up,
            downCount=down,
            flatCount=flat,
            totalAmount=_in_yi(total),
            leaderCode=leader,
            laggardCode=laggard,
        )
