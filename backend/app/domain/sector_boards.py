"""同花顺行业 → 申万二级板块的归组映射。

用途: 把「同花顺 90 个行业」的展示口径，落到「申万二级行业名」的个股归组上，
      从而用全市场个股估值聚合出板块平均/加权 PE、PB。
模块: domain.sector_boards
作者: WorkBuddy
创建/更新时间: 2026-11-29

为什么需要映射（实测 2026-11-29）:
    - 板块指数走势取同花顺行业指数（``bk_881xxx``），这套口径准确且无需登录；
    - 但同花顺**不公开全量成分股**：行业详情页匿名只能翻到第 5 页（100 只），
      第 6 页起强制跳转登录。半导体有 184 只成分股，按代码序取前 100 只做
      加权估值会严重有偏，不能用来算板块 PE/PB。
    - 东方财富 ``RPT_VALUEANALYSIS_DET`` 的每一行都带 ``BOARD_NAME``，
      取值正好是**申万二级行业名**（128 个）。把这 128 个名字按同花顺的
      90 个行业归并，即可在本地聚合出板块估值。

口径说明:
    同花顺 90 个行业与申万二级 128 个并非一一对应：72 个**同名**（东财侧可能
    带 ``Ⅱ`` 后缀，比较前统一去掉），其余 18 个是同花顺把若干申万二级合并成
    一个行业。合并关系写在 ``SW_BOARD_ALIASES`` 里，**只对确认过的组合生效**；
    没有把握的组合宁可不映射（该板块估值留空），也不给错配的数据。
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, Sequence, Tuple

#: 同花顺行业名 → 申万二级板块名（可多个）。只登记与同花顺**不同名**的组合，
#: 同名的走默认规则自动匹配（含去掉 Ⅱ/Ⅲ 后缀后再比）。
SW_BOARD_ALIASES: Dict[str, Tuple[str, ...]] = {
    # 交通运输：同花顺拆成「港口航运 / 公路铁路运输 / 机场航运」三段
    "港口航运": ("航运港口",),
    "公路铁路运输": ("铁路公路",),
    "机场航运": ("航空机场",),
    # 国防军工：同花顺「军工装备」= 申万军工里除军工电子外的四个制造子行业
    "军工装备": ("航空装备", "航天装备", "航海装备", "地面兵装"),
    # 商贸零售：同花顺「零售」不含贸易、互联网电商
    "零售": ("一般零售", "专业连锁"),
    # 社会服务：同花顺把景区与酒店合并
    "旅游及酒店": ("旅游及景区", "酒店餐饮"),
    "其他社会服务": ("专业服务", "体育"),
    # 煤炭：同花顺把焦化并入开采加工
    "煤炭开采加工": ("煤炭开采", "焦炭"),
    # 汽车：同花顺「汽车整车」= 乘用车 + 商用车；「汽车服务及其他」含摩托车
    "汽车整车": ("乘用车", "商用车"),
    "汽车服务及其他": ("汽车服务", "摩托车及其他"),
    # 传媒：同花顺把影视院线、游戏单列，其余并入「文化传媒」
    "文化传媒": ("出版", "广告营销", "数字媒体", "电视广播"),
    # 化工 / 轻工：同花顺用「制品」后缀
    "塑料制品": ("塑料",),
    "橡胶制品": ("橡胶",),
    "石油加工贸易": ("炼化及贸易",),
    # 食品饮料：同花顺「饮料制造」= 啤酒等其他酒 + 软饮料
    "饮料制造": ("非白酒", "饮料乳品"),
    "食品加工制造": ("食品加工",),
    # 能源：同花顺把油气开采与油服合并
    "油气开采及服务": ("油气开采", "油服工程"),
    # 农林牧渔：同花顺把种植业与林业合并
    "种植业与林业": ("种植业", "林业"),
    # 同花顺保留了一级行业口径，申万拆成了多个二级 —— 这几组按整块合并
    "房地产": ("房地产开发", "房地产服务"),
    "钢铁": ("普钢", "特钢", "冶钢原料"),
    "建筑材料": ("水泥", "玻璃玻纤", "装修建材"),
    "建筑装饰": ("房屋建设", "装修装饰", "专业工程", "基础建设", "工程咨询服务"),
    "美容护理": ("个护用品", "化妆品", "医疗美容"),
}

#: 申万行业名的层级后缀，比较前统一剥离
_SUFFIX_RE = re.compile(r"[ⅠⅡⅢ]+$")


def normalize_board_name(name: str) -> str:
    """剥离申万行业名的 Ⅰ/Ⅱ/Ⅲ 后缀。

    Args:
        name: 原始板块名，如 ``IT服务Ⅱ``。

    Returns:
        归一化名称，如 ``IT服务``。
    """
    return _SUFFIX_RE.sub("", (name or "").strip())


def target_boards(sector_name: str) -> Tuple[str, ...]:
    """同花顺行业名对应的申万二级板块名（归一化后）。

    Args:
        sector_name: 同花顺行业名，如 ``半导体``。

    Returns:
        归一化板块名元组；无别名时返回自身单元素元组。
    """
    alias = SW_BOARD_ALIASES.get(sector_name)
    if alias:
        return tuple(normalize_board_name(x) for x in alias)
    return (normalize_board_name(sector_name),)


def resolve_boards(sector_name: str, available: Iterable[str]) -> Tuple[str, ...]:
    """在**实际出现过的板块名**里解析出该行业对应的原始板块名。

    之所以要用实际值来解析：东财给的 ``BOARD_NAME`` 带 ``Ⅱ`` 后缀，
    不能凭字面拼出来，必须在真实取值集合里比对归一化后的名字。

    Args:
        sector_name: 同花顺行业名。
        available: 全市场出现过的 ``BOARD_NAME`` 集合。

    Returns:
        命中的原始板块名元组；一个都没命中时为空元组（该板块估值留空）。
    """
    wanted = set(target_boards(sector_name))
    matched = [name for name in available if normalize_board_name(name) in wanted]
    # 同一归一化名同时出现多个层级时，优先留二级（Ⅱ），其余丢弃避免重复计权
    picked: Dict[str, str] = {}
    for name in matched:
        key = normalize_board_name(name)
        current = picked.get(key)
        if current is None or (name.endswith("Ⅱ") and not current.endswith("Ⅱ")):
            picked[key] = name
    return tuple(sorted(picked.values()))


def unmapped_boards(available: Iterable[str], sector_names: Sequence[str]) -> Tuple[str, ...]:
    """反查：哪些板块名没有被任何同花顺行业认领（用于自检）。

    Args:
        available: 全市场出现过的 ``BOARD_NAME``。
        sector_names: 同花顺行业名列表。

    Returns:
        未被认领的板块名元组。
    """
    claimed = set()
    names = list(available)
    for sector in sector_names:
        claimed.update(resolve_boards(sector, names))
    return tuple(sorted(name for name in names if name not in claimed))
