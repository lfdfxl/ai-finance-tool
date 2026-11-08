"""基金分类体系（对齐支付宝/蚂蚁财富的一级分类 + 天天基金细分类）。

模块: domain.fund_category
作者: WorkBuddy
创建/更新时间: 2026-11-08

为什么要自己定义分类，而不是直接把天天基金的 category 字段丢给前端:
    天天基金清单里的 category 原始值实测有 33 种（2026-11-08 全量 28297 只），
    形如「债券型-混合二级」「QDII-混合偏股」「FOF-稳健型」，粒度太碎，
    直接展示等于把内部编码暴露给用户。支付宝/蚂蚁财富的做法是
    **一级分类（用户能懂）+ 二级细分类（想细分时可选）**，本模块按这个思路映射。

一级分类（资产类型）：全部 / 股票型 / 混合型 / 债券型 / 指数型 / QDII / 货币型 /
FOF / 场内ETF / 其他。
    注意「场内 ETF」在天天基金清单里**并不单列**——ETF 和它的联接基金混在
    「指数型-股票」等分类里，只能按名称判定：名称含 ETF 且不含「联接」。

二级细分类：债券型、指数型、混合型、QDII、货币型、FOF 各自再细分。

匹配规则:
    - ``exact``：category 原始值完全相等；
    - ``prefixes``：category 以指定前缀开头；
    - ``name_keywords`` / ``exclude_names``：按名称判定（目前只用于 ETF）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

ALL = "ALL"


@dataclass(frozen=True)
class FundCategory:
    """一个可选的分类筛选项。

    Attributes:
        key: 前端提交的稳定标识。
        label: 中文名。
        group: 所属分组（前端用 optgroup 展示）。
        exact: category 原始值完全匹配才命中。
        prefixes: category 以这些前缀开头即命中。
        name_keywords: 名称需包含这些关键词（大小写不敏感）。
        exclude_names: 名称包含这些词则不命中（用于排除「联接」等）。
    """

    key: str
    label: str
    group: str
    exact: Tuple[str, ...] = ()
    prefixes: Tuple[str, ...] = ()
    name_keywords: Tuple[str, ...] = ()
    exclude_names: Tuple[str, ...] = ()


CATEGORIES: Tuple[FundCategory, ...] = (
    # ---- 一级：资产类型 ----
    FundCategory(ALL, "全部", "资产类型"),
    FundCategory("STOCK", "股票型", "资产类型", exact=("股票型",)),
    FundCategory("MIXED", "混合型", "资产类型", prefixes=("混合型",)),
    FundCategory("BOND", "债券型", "资产类型", prefixes=("债券型",)),
    FundCategory("INDEX", "指数型", "资产类型", prefixes=("指数型",)),
    FundCategory("QDII", "QDII", "资产类型", prefixes=("QDII",)),
    FundCategory("MONEY", "货币型", "资产类型", prefixes=("货币型",)),
    FundCategory("FOF", "FOF", "资产类型", prefixes=("FOF",)),
    FundCategory(
        "ETF", "场内ETF", "资产类型",
        name_keywords=("ETF",), exclude_names=("联接",),
    ),
    FundCategory("OTHER", "其他（REITs/商品等）", "资产类型", exact=("Reits", "商品", "")),
    # ---- 债券型细分 ----
    FundCategory("BOND_LONG", "债券型 · 长债", "债券型细分", exact=("债券型-长债",)),
    FundCategory("BOND_MIDSHORT", "债券型 · 中短债", "债券型细分", exact=("债券型-中短债",)),
    FundCategory("BOND_RATE", "债券型 · 利率债", "债券型细分", exact=("债券型-利率债",)),
    FundCategory("BOND_CREDIT", "债券型 · 信用债", "债券型细分", exact=("债券型-信用债",)),
    FundCategory("BOND_HYBRID1", "债券型 · 混合一级", "债券型细分", exact=("债券型-混合一级",)),
    FundCategory("BOND_HYBRID2", "债券型 · 混合二级", "债券型细分", exact=("债券型-混合二级",)),
    # ---- 指数型细分 ----
    FundCategory("INDEX_STOCK", "指数型 · 股票", "指数型细分", exact=("指数型-股票",)),
    FundCategory("INDEX_FIXED", "指数型 · 固收", "指数型细分", exact=("指数型-固收",)),
    FundCategory("INDEX_OVERSEAS", "指数型 · 海外股票", "指数型细分", exact=("指数型-海外股票",)),
    FundCategory("INDEX_OTHER", "指数型 · 其他", "指数型细分", exact=("指数型-其他",)),
    # ---- 混合型细分 ----
    FundCategory("MIXED_STOCK", "混合型 · 偏股", "混合型细分", exact=("混合型-偏股",)),
    FundCategory("MIXED_FLEX", "混合型 · 灵活配置", "混合型细分", exact=("混合型-灵活",)),
    FundCategory("MIXED_BALANCE", "混合型 · 平衡", "混合型细分", exact=("混合型-平衡",)),
    FundCategory("MIXED_BOND", "混合型 · 偏债", "混合型细分", exact=("混合型-偏债",)),
    FundCategory("MIXED_ABS", "混合型 · 绝对收益", "混合型细分", exact=("混合型-绝对收益",)),
    # ---- QDII 细分 ----
    FundCategory("QDII_STOCK", "QDII · 股票", "QDII细分", exact=("QDII-普通股票",)),
    FundCategory("QDII_HYBRID", "QDII · 混合", "QDII细分", prefixes=("QDII-混合",)),
    FundCategory("QDII_BOND", "QDII · 债券", "QDII细分", exact=("QDII-纯债", "QDII-混合债")),
    FundCategory("QDII_FOF", "QDII · FOF", "QDII细分", exact=("QDII-FOF",)),
    FundCategory("QDII_COMMODITY", "QDII · 商品", "QDII细分", exact=("QDII-商品",)),
    FundCategory("QDII_REITS", "QDII · REITs", "QDII细分", exact=("QDII-REITs",)),
    # ---- 货币型与 FOF 细分 ----
    FundCategory("MONEY_NORMAL", "货币型 · 普通货币", "货币型细分", exact=("货币型-普通货币",)),
    FundCategory("MONEY_FLOAT", "货币型 · 浮动净值", "货币型细分", exact=("货币型-浮动净值",)),
    FundCategory("FOF_STEADY", "FOF · 稳健型", "FOF细分", exact=("FOF-稳健型",)),
    FundCategory("FOF_BALANCE", "FOF · 均衡型", "FOF细分", exact=("FOF-均衡型",)),
    FundCategory("FOF_AGGRESSIVE", "FOF · 进取型", "FOF细分", exact=("FOF-进取型",)),
)

#: 分组展示顺序
GROUP_ORDER: Tuple[str, ...] = (
    "资产类型", "债券型细分", "指数型细分", "混合型细分", "QDII细分", "货币型细分", "FOF细分",
)

_BY_KEY: Dict[str, FundCategory] = {c.key: c for c in CATEGORIES}


def is_valid_key(key: Optional[str]) -> bool:
    """分类 key 是否受支持（None 视为不过滤）。"""
    if key is None or key == "" or key == ALL:
        return True
    return key in _BY_KEY


def matches(category: FundCategory, raw_category: str, name: str) -> bool:
    """判断一条基金是否命中给定分类。"""
    raw = raw_category or ""
    if category.exact and raw in category.exact:
        return True
    if category.prefixes and any(raw.startswith(p) for p in category.prefixes):
        return True
    if category.name_keywords:
        upper = (name or "").upper()
        if any(k in upper for k in category.name_keywords) and not any(
            x in (name or "") for x in category.exclude_names
        ):
            return True
    return False


def filter_entries(entries: Sequence, key: Optional[str]) -> List:
    """按分类 key 过滤基金清单条目。

    Args:
        entries: ``FundCatalogEntry`` 序列。
        key: 分类 key；``ALL`` / 空 / None 表示不过滤。

    Returns:
        命中的条目列表（保持原顺序）。
    """
    if not key or key == ALL:
        return list(entries)
    category = _BY_KEY.get(key)
    if category is None:
        return list(entries)
    return [e for e in entries if matches(category, getattr(e, "category", ""), getattr(e, "name", ""))]


def label_of(key: Optional[str]) -> str:
    """分类 key 的中文名（未知 key 返回原样）。"""
    if not key:
        return "全部"
    category = _BY_KEY.get(key)
    return category.label if category else key


def tree() -> List[Dict[str, object]]:
    """分类树（前端渲染下拉用），按分组顺序输出。"""
    out: List[Dict[str, object]] = []
    for group in GROUP_ORDER:
        items = [
            {"key": c.key, "label": c.label}
            for c in CATEGORIES
            if c.group == group
        ]
        if items:
            out.append({"group": group, "items": items})
    return out
