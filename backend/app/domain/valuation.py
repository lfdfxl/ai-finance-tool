"""估值带（分位数）计算。

用途: 按分位数法计算高估/平均/低估三条水平线。
模块: domain.valuation
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: 标准库 decimal

算法来源与口径（重要）:
    采用**线性插值分位数**（等价于 numpy 默认的 ``method='linear'``，
    亦即 R 语言 ``quantile(type=7)``）。给定升序样本 x[0..n-1] 与分位 p∈[0,1]:

        pos = (n - 1) * p
        lo  = floor(pos), hi = min(lo + 1, n - 1)
        frac = pos - lo
        Q(p) = x[lo] + (x[hi] - x[lo]) * frac

    选择该定义的原因：与主流数据分析工具一致，且在小样本、单调区间上
    有界（Q(p) 恒落在 [min, max] 内）。

精度:
    全程 Decimal 运算，禁止 float 参与；中间结果保留 12 位小数，
    最终结果统一保留 4 位小数（ROUND_HALF_UP），与价格/比率展示精度一致。

边界条件:
    - 空样本 -> 返回 None（不补零、不猜测）。
    - 单样本 -> 三条线都等于该样本值。
    - 非正样本（PE<=0、PB<=0）默认被过滤，见 ``filter_positive``。

时区:
    本模块与时间无关，仅处理数值序列。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Optional, Sequence

#: 中间计算保留精度
WORK_SCALE = 12
#: 最终结果保留精度
RESULT_SCALE = 4

_ZERO = Decimal(0)
_ONE = Decimal(1)
_TWO = Decimal(2)

#: 结果量化模板
_QUANT_RESULT = Decimal(1).scaleb(-RESULT_SCALE)
_QUANT_WORK = Decimal(1).scaleb(-WORK_SCALE)


def to_decimal(value: object) -> Optional[Decimal]:
    """把任意数值安全转换为 Decimal。

    Args:
        value: 数值、字符串或 None。

    Returns:
        Decimal 或 None（输入为空或不可解析时）。

    Example:
        >>> to_decimal("3.14")
        Decimal('3.14')
        >>> to_decimal(None) is None
        True
    """
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - 数据源字段脏数据需静默跳过
        return None


def filter_positive(values: Sequence[Optional[Decimal]]) -> list[Decimal]:
    """过滤非正数与空值。

    亏损股 PE 为负，市净率为负表示净资产为负，均不具备估值分位意义，
    因此不参与分位数计算（但图表仍可显示该点，由上层保留原值）。

    Args:
        values: 原始序列，可含 None。

    Returns:
        仅含严格大于 0 的 Decimal 列表。

    Example:
        >>> filter_positive([Decimal("10"), Decimal("-3"), None, Decimal("0")])
        [Decimal('10')]
    """
    out: list[Decimal] = []
    for v in values:
        d = to_decimal(v)
        if d is not None and d > _ZERO:
            out.append(d)
    return out


def quantile(sorted_values: Sequence[Decimal], p: Decimal) -> Optional[Decimal]:
    """计算升序样本的线性插值分位数。

    Args:
        sorted_values: **已升序排列**的 Decimal 序列。
        p: 分位点，取值 [0, 1]，如 ``Decimal("0.8")``。

    Returns:
        分位数值；样本为空时返回 None。结果保留 4 位小数。

    Raises:
        ValueError: 当 ``p`` 不在 [0, 1] 区间内。

    Example:
        >>> xs = [Decimal(i) for i in (1, 2, 3, 4, 5)]
        >>> quantile(xs, Decimal("0.5"))
        Decimal('3.0000')
        >>> quantile(xs, Decimal("0.8"))
        Decimal('4.2000')
    """
    if p < _ZERO or p > _ONE:
        raise ValueError(f"分位点必须落在 [0, 1]，收到 {p}")
    n = len(sorted_values)
    if n == 0:
        return None
    if n == 1:
        return sorted_values[0].quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)

    pos = (Decimal(n - 1) * p).quantize(_QUANT_WORK, rounding=ROUND_HALF_UP)
    lo = int(pos.to_integral_value(rounding=ROUND_FLOOR))
    hi = min(lo + 1, n - 1)
    frac = pos - Decimal(lo)
    if frac == _ZERO:
        result = sorted_values[lo]
    else:
        result = sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac
    return result.quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class BandTriple:
    """一条估值带的三个分位值。

    Attributes:
        high: 高估线（默认 P80）。
        avg: 平均线（默认 P50）。
        low: 低估线（默认 P20）。
        sample_size: 参与计算的有效样本数。
        filtered_out: 因非正/缺失被排除的样本数。
    """

    high: Optional[Decimal]
    avg: Optional[Decimal]
    low: Optional[Decimal]
    sample_size: int
    filtered_out: int

    def as_dict(self) -> dict:
        """转成可 JSON 序列化的字典（Decimal -> str，保留精度）。"""
        return {
            "high": _dec2str(self.high),
            "avg": _dec2str(self.avg),
            "low": _dec2str(self.low),
            "sampleSize": self.sample_size,
            "filteredOut": self.filtered_out,
        }


def _dec2str(value: Optional[Decimal]) -> Optional[str]:
    """Decimal -> 定长字符串，None 透传。

    以字符串而非 JSON number 返回，避免 JS 端浮点二次精度损失；
    前端用 decimal.js 处理。
    """
    if value is None:
        return None
    return str(value.quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP))


def compute_bands(
    raw_values: Sequence[Optional[Decimal]],
    high_percentile: Decimal = Decimal("0.8"),
    low_percentile: Decimal = Decimal("0.2"),
    *,
    drop_non_positive: bool = True,
) -> BandTriple:
    """按分位数法计算高估/平均/低估三条水平线。

    Args:
        raw_values: 原始指标序列，可含 None 与非正值。
        high_percentile: 高估线分位，默认 0.8。
        low_percentile: 低估线分位，默认 0.2。
        drop_non_positive: 是否剔除 <=0 的样本。价格指标可设为 False。

    Returns:
        BandTriple。样本为空时三值均为 None 且 sample_size=0。

    Raises:
        ValueError: 分位点越界，或 ``low_percentile >= high_percentile``。

    Example:
        >>> vals = [Decimal(str(v)) for v in range(1, 11)]
        >>> b = compute_bands(vals)
        >>> b.low, b.avg, b.high
        (Decimal('2.8000'), Decimal('5.5000'), Decimal('8.2000'))
    """
    if low_percentile >= high_percentile:
        raise ValueError("低估分位必须小于高估分位")

    total = len(raw_values)
    if drop_non_positive:
        values = filter_positive(raw_values)
    else:
        values = [d for d in (to_decimal(v) for v in raw_values) if d is not None]
    filtered_out = total - len(values)

    if not values:
        return BandTriple(None, None, None, 0, filtered_out)

    values.sort()
    return BandTriple(
        high=quantile(values, high_percentile),
        avg=quantile(values, Decimal("0.5")),
        low=quantile(values, low_percentile),
        sample_size=len(values),
        filtered_out=filtered_out,
    )


__all__ = [
    "BandTriple",
    "compute_bands",
    "filter_positive",
    "quantile",
    "to_decimal",
    "RESULT_SCALE",
    "WORK_SCALE",
]
