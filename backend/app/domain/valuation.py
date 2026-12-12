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
from typing import List, Optional, Sequence, Tuple

#: 中间计算保留精度
WORK_SCALE = 12
#: 最终结果保留精度
RESULT_SCALE = 4

_ZERO = Decimal(0)
_ONE = Decimal(1)
_TWO = Decimal(2)

#: IQR 去极值倍数。1.5 是 Tukey 的常规取法，理杏仁指数估值同样用四分位法
#: 剔除极端 PE（其披露的剔除率约 3%~8%）。
DEFAULT_IQR_K = Decimal("1.5")

#: 分位计算的时间抽样步长（按交易日计）。同一财报季内 EPS 恒定，PE 的逐日变化
#: 就是股价变化，日频样本高度自相关；每 5 个交易日取 1 点更接近\"估值分布\"。
DEFAULT_STRIDE = 5

#: 去极值后剩余样本的下限。低于此数就不再去极值，避免小样本被啃光。
_MIN_SAMPLE_AFTER_IQR = 5

#: 抽样后至少保留的样本数。用户把区间缩到 1 个月时，若仍按 5 日抽样只剩 4 个点，
#: 分位就成了 4 个数里的排名，毫无意义。步长按样本量自适应：样本少就退回逐点。
_MIN_SAMPLES_FOR_STRIDE = 60

#: 均值±kσ 的默认倍数（东财/雪球 PE Band 用 1.5 倍与 3 倍，此处取内轨）
DEFAULT_SIGMA_K = Decimal("1.5")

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
        avg: 中位线（高低轨中点，保证三条线等距）。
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


def build_sample(
    raw_values: Sequence[Optional[Decimal]],
    *,
    drop_non_positive: bool,
    iqr_k: Optional[Decimal],
    stride: int,
) -> Tuple[List[Decimal], int]:
    """把原始序列整理成可算分位的样本。

    处理顺序有讲究：
        1. 先转 Decimal、剔无效值与非正值。亏损股 PE 为负、净资产为负的 PB
           都没有估值分位意义；这一步必须在抽样前做，否则抽样步长会被脏值占位。
        2. 再按时间等距抽样（保留尾部）。若先排序再抽样，得到的是均匀取值，
           分布形状被抹平；自相关只能沿时间轴打折。
        3. 排序后按 IQR 剔除极端值。PE 右偏厚尾，个别极高值会把上轨推飞。

    Args:
        raw_values: 原始序列，可含 None 与非正值，按时间升序。
        drop_non_positive: 是否剔除 <=0 的样本。价格指标传 False。
        iqr_k: 去极值倍数；None 表示不去极值。
        stride: 抽样步长，1 表示逐点。

    Returns:
        ``(升序样本, 被剔除的样本数)``。剔除数只含**无效值与极端值**，
        抽样丢掉的点不计入：抽样是口径选择而非脏数据，混在一起会让用户
        看到"剔除 1200 个"而误以为数据有问题。因此
        ``sample_size + filtered_out <= 原始长度``，差额就是抽样量。
    """
    total = len(raw_values)
    valid: List[Decimal] = []
    for item in raw_values:
        d = to_decimal(item)
        if d is None:
            continue
        if drop_non_positive and d <= _ZERO:
            continue
        valid.append(d)
    removed = total - len(valid)

    step = max(1, int(stride))
    if step > 1:
        # 自适应：区间很短时按原步长抽完只剩个位数样本，分位就退化成
        # 「4 个数里排第几」。宁可逐点，也不要一个看似精确的伪分位。
        affordable = max(1, len(valid) // _MIN_SAMPLES_FOR_STRIDE)
        step = max(1, min(step, affordable))
    if step > 1 and len(valid) > step:
        # 从尾部等距取样：最后一点必须留在样本里，它往往就是\"当前值\"。
        # 抽样丢掉的点**不计入 filtered_out** —— 那是口径选择，不是脏数据，
        # 混在一起会让用户看到\"剔除 1200 个\"而误以为数据有问题。
        sampled = [valid[i] for i in range(len(valid) - 1, -1, -step)][::-1]
    else:
        sampled = valid

    values = sorted(sampled)

    if iqr_k is not None and len(values) >= _MIN_SAMPLE_AFTER_IQR:
        q1 = quantile(values, Decimal("0.25"))
        q3 = quantile(values, Decimal("0.75"))
        if q1 is not None and q3 is not None:
            spread = q3 - q1
            if spread > _ZERO:
                low_fence = q1 - iqr_k * spread
                high_fence = q3 + iqr_k * spread
                kept = [v for v in values if low_fence <= v <= high_fence]
                if len(kept) >= _MIN_SAMPLE_AFTER_IQR:
                    removed += len(values) - len(kept)
                    values = kept

    return values, removed


def percentile_of(value: Optional[Decimal], sorted_values: Sequence[Decimal]) -> Optional[Decimal]:
    """当前值在样本中的分位（0~1）。

    口径与理杏仁一致：``小于当前值的样本数 / (n - 1)``，最小值 0、最大值 1。
    之所以不用 ``<= / n``，是为了让\"处于历史最低点\"显示 0% 而不是 1/n。

    Args:
        value: 当前值。
        sorted_values: 已升序的有效样本。

    Returns:
        分位（保留 4 位）；样本不足 2 个或当前值为空时返回 None。
    """
    current = to_decimal(value)
    n = len(sorted_values)
    if current is None or n < 2:
        return None
    less = 0
    for item in sorted_values:
        if item >= current:
            break
        less += 1
    # 当前值可能落在样本之外（例如 PE/PB 的当日值与已入库序列末点不同），
    # 此时 less 会等于 n，除以 n-1 就超过 1 了，必须夹到上界。
    less = min(less, n - 1)
    return (Decimal(less) / Decimal(n - 1)).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)


def zscore(value: Optional[Decimal], sorted_values: Sequence[Decimal]) -> Optional[Decimal]:
    """当前值相对样本均值的标准差倍数。

    作为分位数的交叉验证：分位说\"贵\"、z-score 却接近 0，通常意味着分布很窄，
    轻微偏离就会顶到分位极值。保留 2 位小数即可，再多是假精度。

    Args:
        value: 当前值。
        sorted_values: 已升序的有效样本。

    Returns:
        z 值；样本不足 2 个或标准差为 0 时返回 None。
    """
    current = to_decimal(value)
    n = len(sorted_values)
    if current is None or n < 2:
        return None
    mean = sum(sorted_values) / Decimal(n)
    variance = sum((item - mean) ** 2 for item in sorted_values) / Decimal(n - 1)
    if variance <= _ZERO:
        return None
    std = variance.sqrt()
    return ((current - mean) / std).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_bands(
    raw_values: Sequence[Optional[Decimal]],
    high_percentile: Decimal = Decimal("0.8"),
    low_percentile: Decimal = Decimal("0.2"),
    *,
    drop_non_positive: bool = True,
    iqr_k: Optional[Decimal] = None,
    stride: int = 1,
) -> BandTriple:
    """按分位数法计算高估/中位/低估三条水平线。

    三条线在图上必须等距：中位线取高估线与低估线的中点，而不是样本的 P50。
    分位值之间天然不等距（分布偏斜时 P50 会贴向一侧），用户看到的中位线
    就会一会儿靠上轨、一会儿靠下轨，读图时无法作为基准。

    Args:
        raw_values: 原始指标序列（按时间升序），可含 None 与非正值。
        high_percentile: 高估线分位，默认 0.8。
        low_percentile: 低估线分位，默认 0.2。
        drop_non_positive: 是否剔除 <=0 的样本。价格指标可设为 False。
        iqr_k: 去极值倍数；``None``（默认）表示不去极值。
        stride: 抽样步长；``1``（默认）表示逐点。口径由调用方决定，
            函数本身不预设，否则每个调用点都会被静默改变。

    Returns:
        BandTriple。``avg`` 为 ``(high + low) / 2``；样本为空时三值均为 None
        且 sample_size=0。

    Raises:
        ValueError: 分位点越界，或 ``low_percentile >= high_percentile``。

    Example:
        >>> vals = [Decimal(str(v)) for v in range(1, 11)]
        >>> b = compute_bands(vals, stride=1, iqr_k=None)
        >>> b.low, b.avg, b.high
        (Decimal('2.8000'), Decimal('5.5000'), Decimal('8.2000'))
    """
    if low_percentile >= high_percentile:
        raise ValueError("低估分位必须小于高估分位")

    values, removed = build_sample(
        raw_values,
        drop_non_positive=drop_non_positive,
        iqr_k=iqr_k,
        stride=stride,
    )
    if not values:
        return BandTriple(None, None, None, 0, removed)

    high = quantile(values, high_percentile)
    low = quantile(values, low_percentile)
    avg = (
        ((high + low) / _TWO).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)
        if high is not None and low is not None
        else None
    )
    return BandTriple(
        high=high,
        avg=avg,
        low=low,
        sample_size=len(values),
        filtered_out=removed,
    )


def compute_bands_normal(
    raw_values: Sequence[Optional[Decimal]],
    sigma_k: Decimal = DEFAULT_SIGMA_K,
    *,
    drop_non_positive: bool = True,
    iqr_k: Optional[Decimal] = None,
    stride: int = 1,
) -> BandTriple:
    """按均值±kσ 计算三条水平线（``BandMethod.NORMAL``）。

    只作为分位数的对照口径：PE 分布右偏厚尾，σ 会被极端值放大，上轨容易飘到
    没有样本的区域。因此**不自研平滑、不替换默认口径**，仅提供给愿意看
    \"偏离几个标准差\"的用户。

    Args:
        raw_values: 原始指标序列（按时间升序）。
        sigma_k: 标准差倍数，默认 1.5。
        drop_non_positive: 同 :func:`compute_bands`。
        iqr_k: 同 :func:`compute_bands`。
        stride: 同 :func:`compute_bands`。

    Returns:
        BandTriple，``avg`` 为均值、``high`` 为 μ+kσ、``low`` 为 μ-kσ。
    """
    if sigma_k <= _ZERO:
        raise ValueError("标准差倍数必须大于 0")

    values, removed = build_sample(
        raw_values,
        drop_non_positive=drop_non_positive,
        iqr_k=iqr_k,
        stride=stride,
    )
    n = len(values)
    if n == 0:
        return BandTriple(None, None, None, 0, removed)

    mean = (sum(values) / Decimal(n)).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)
    if n < 2:
        return BandTriple(mean, mean, mean, 1, removed)

    variance = sum((item - sum(values) / Decimal(n)) ** 2 for item in values) / Decimal(n - 1)
    std = variance.sqrt() if variance > _ZERO else _ZERO
    offset = (std * sigma_k).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP)
    return BandTriple(
        high=(mean + offset).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP),
        avg=mean,
        low=(mean - offset).quantize(_QUANT_RESULT, rounding=ROUND_HALF_UP),
        sample_size=n,
        filtered_out=removed,
    )


__all__ = [
    "BandTriple",
    "build_sample",
    "compute_bands",
    "compute_bands_normal",
    "filter_positive",
    "percentile_of",
    "quantile",
    "to_decimal",
    "zscore",
    "DEFAULT_IQR_K",
    "DEFAULT_SIGMA_K",
    "DEFAULT_STRIDE",
    "RESULT_SCALE",
    "WORK_SCALE",
]
