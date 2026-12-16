"""基金分红 / 份额折算事件领域对象。

用途: 表示基金 F10 分红送配页解析出的一条事件，供定投现金分红口径使用。
模块: domain.fund_event
作者: WorkBuddy
创建/更新: 2026-12-16
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

#: 现金分红：value 为每份现金分红（元）
EVENT_DIVIDEND = "DIVIDEND"
#: 份额折算 / 分拆：value 为 1 份折算后份额数（如 1:2 记 2）
EVENT_SPLIT = "SPLIT"

#: 合法事件类型
EVENT_KINDS = (EVENT_DIVIDEND, EVENT_SPLIT)


@dataclass(frozen=True)
class FundEvent:
    """一条基金分红或份额折算事件。

    Attributes:
        day: 事件日期（除息日 / 拆分折算日，北京时间）。
        kind: ``EVENT_DIVIDEND`` 或 ``EVENT_SPLIT``。
        value: 分红为每份现金（元）；拆分为 1 份折算后的份额数。
    """

    day: date
    kind: str
    value: Decimal
