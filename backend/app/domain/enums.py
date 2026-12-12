"""领域枚举与常量。

用途: 定义市场、复权方式、指标、估值算法等受控词表，避免魔法字符串散落各层。
模块: domain.enums
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: 仅标准库
"""

from __future__ import annotations

from enum import StrEnum
from typing import Dict, Tuple


class Market(StrEnum):
    """市场类型。

    与数据源 secid 前缀的映射见 ``MARKET_SECID_PREFIX``。
    """

    A_SHARE = "A_SHARE"
    HK = "HK"


class Adjust(StrEnum):
    """复权方式。

    Attributes:
        QFQ: 前复权（默认）。
        NONE: 不复权（除权价）。
        HFQ: 后复权。
    """

    QFQ = "QFQ"
    NONE = "NONE"
    HFQ = "HFQ"


class Metric(StrEnum):
    """指标类型。"""

    PRICE = "PRICE"
    PE = "PE"
    PB = "PB"


class BandMethod(StrEnum):
    """估值带算法。

    Attributes:
        QUANTILE: 分位数法（默认）。对右偏厚尾的 PE 分布稳健，是本项目的主口径。
        NORMAL: 均值±kσ。只作对照：σ 会被极端 PE 放大，上轨容易落到没有样本的区域。
    """

    QUANTILE = "QUANTILE"
    NORMAL = "NORMAL"


#: 复权方式 -> 东方财富 kline 的 fqt 参数
ADJUST_TO_FQT: Dict[Adjust, int] = {
    Adjust.NONE: 0,
    Adjust.QFQ: 1,
    Adjust.HFQ: 2,
}

#: 复权方式 -> 前端展示文案
ADJUST_LABEL: Dict[Adjust, str] = {
    Adjust.QFQ: "前复权",
    Adjust.NONE: "不复权（除权价）",
    Adjust.HFQ: "后复权",
}

#: 市场 -> 东方财富 secid 市场前缀
MARKET_SECID_PREFIX: Dict[Market, str] = {
    Market.A_SHARE: "",   # A 股需按交易所区分：沪 1 / 深 0 / 北 0
    Market.HK: "116",
}

#: A 股代码 -> 交易所标识（东方财富 secid 前缀）
A_SHARE_EXCHANGE_PREFIX: Dict[str, str] = {
    "6": "1",     # 沪市主板 / 科创板 688
    "5": "1",     # 沪市基金
    "9": "1",     # 沪市 B 股
    "0": "0",     # 深市主板 / 中小板
    "3": "0",     # 创业板
    "2": "0",     # 深市 B 股
    "4": "0",     # 北交所
    "8": "0",     # 北交所
}

#: 各市场证券代码长度约束
CODE_LENGTH: Dict[Market, Tuple[int, int]] = {
    Market.A_SHARE: (6, 6),
    Market.HK: (5, 5),
}

#: A 股默认币种
MARKET_CURRENCY: Dict[Market, str] = {
    Market.A_SHARE: "CNY",
    Market.HK: "HKD",
}

#: 免责声明（常驻展示，任何涉及投资参考的响应都必须携带）
DISCLAIMER = "数据仅供参考，不构成投资建议。行情可能延迟。"

#: 示例数据角标文案（provider 回退到 sample 时前端强制展示）
SAMPLE_BADGE = "示例数据"
