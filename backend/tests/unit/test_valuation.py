"""估值带（分位数）计算单元测试。

用途: 验证线性插值分位数的正确性、边界条件与 Decimal 精度。
模块: tests.unit.test_valuation
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domain.valuation import (
    BandTriple,
    build_sample,
    compute_bands,
    compute_bands_normal,
    filter_positive,
    percentile_of,
    quantile,
    to_decimal,
    zscore,
)


class TestToDecimal:
    """``to_decimal`` 转换行为。"""

    def test_string_to_decimal(self) -> None:
        """字符串应精确转换，不经过 float。"""
        assert to_decimal("3.14") == Decimal("3.14")
        assert to_decimal("0.1") == Decimal("0.1")

    def test_none_and_empty(self) -> None:
        """空值返回 None，不补零。"""
        assert to_decimal(None) is None
        assert to_decimal("") is None

    def test_invalid_returns_none(self) -> None:
        """不可解析的脏数据静默返回 None，不抛异常。"""
        assert to_decimal("abc") is None
        assert to_decimal({}) is None

    def test_decimal_passthrough(self) -> None:
        """已是 Decimal 时原样返回。"""
        d = Decimal("1.005")
        assert to_decimal(d) is d


class TestFilterPositive:
    """非正样本过滤（亏损股 PE 不参与分位计算）。"""

    def test_drops_negative_and_zero_and_none(self) -> None:
        """负数、零、None 均被剔除。"""
        result = filter_positive([Decimal("10"), Decimal("-3"), Decimal("0"), None, Decimal("2.5")])
        assert result == [Decimal("10"), Decimal("2.5")]

    def test_all_invalid_returns_empty(self) -> None:
        """全为非正/空时返回空列表。"""
        assert filter_positive([Decimal("-1"), None, Decimal("0")]) == []


class TestQuantile:
    """线性插值分位数。"""

    def test_median_of_one_to_ten(self) -> None:
        """1..10 的中位数为 5.5。"""
        xs = [Decimal(i) for i in range(1, 11)]
        assert quantile(xs, Decimal("0.5")) == Decimal("5.5000")

    def test_p80_of_one_to_ten(self) -> None:
        """1..10 的 P80 为 8.2（线性插值）。"""
        xs = [Decimal(i) for i in range(1, 11)]
        assert quantile(xs, Decimal("0.8")) == Decimal("8.2000")

    def test_p20_of_one_to_ten(self) -> None:
        """1..10 的 P20 为 2.8。"""
        xs = [Decimal(i) for i in range(1, 11)]
        assert quantile(xs, Decimal("0.2")) == Decimal("2.8000")

    def test_bounds_are_respected(self) -> None:
        """分位数恒落在样本区间内。"""
        xs = [Decimal("1"), Decimal("5"), Decimal("9")]
        assert quantile(xs, Decimal("0")) == Decimal("1.0000")
        assert quantile(xs, Decimal("1")) == Decimal("9.0000")

    def test_single_sample(self) -> None:
        """单样本时所有分位都等于该样本。"""
        xs = [Decimal("7.5")]
        assert quantile(xs, Decimal("0.2")) == Decimal("7.5000")
        assert quantile(xs, Decimal("0.8")) == Decimal("7.5000")

    def test_empty_returns_none(self) -> None:
        """空样本返回 None，不补零。"""
        assert quantile([], Decimal("0.5")) is None

    def test_out_of_range_raises(self) -> None:
        """分位点越界抛 ValueError。"""
        with pytest.raises(ValueError):
            quantile([Decimal("1")], Decimal("1.5"))
        with pytest.raises(ValueError):
            quantile([Decimal("1")], Decimal("-0.1"))

    def test_precision_is_exact_decimal(self) -> None:
        """小数样本不应出现浮点误差（0.1+0.2 类问题）。"""
        xs = [Decimal("0.1"), Decimal("0.2")]
        assert quantile(xs, Decimal("0.6")) == Decimal("0.1600")
        assert quantile(xs, Decimal("0.5")) == Decimal("0.1500")


class TestComputeBands:
    """``compute_bands`` 组合行为。"""

    def test_default_band_percentiles(self) -> None:
        """默认低估=P20、高估=P80，中位线取两者中点。"""
        values = [Decimal(i) for i in range(1, 11)]
        bands = compute_bands(values)
        assert bands.low == Decimal("2.8000")
        assert bands.avg == Decimal("5.5000")
        assert bands.high == Decimal("8.2000")
        assert bands.sample_size == 10
        assert bands.filtered_out == 0

    def test_three_bands_are_equally_spaced(self) -> None:
        """偏斜分布下三条线仍严格等距：中位线必须在高低轨正中。"""
        # 右偏序列: P50 会贴着下轨, 若用 P50 画中位线则三条线不等距
        values = [Decimal(i) for i in range(1, 21)] + [Decimal(60), Decimal(80)]
        bands = compute_bands(values, stride=1, iqr_k=None)
        assert bands.high is not None and bands.low is not None
        assert bands.avg == ((bands.high + bands.low) / 2).quantize(Decimal("0.0001"))
        assert (bands.avg - bands.low) == (bands.high - bands.avg)

    def test_negative_pe_excluded_from_calculation(self) -> None:
        """亏损股负 PE 被剔除，但计入 filtered_out。"""
        values = [Decimal("10"), Decimal("20"), Decimal("-5"), Decimal("30")]
        bands = compute_bands(values)
        assert bands.sample_size == 3
        assert bands.filtered_out == 1
        # 仅用 [10, 20, 30] 计算
        assert bands.avg == Decimal("20.0000")

    def test_can_keep_non_positive(self) -> None:
        """价格序列可关闭剔除逻辑。"""
        values = [Decimal("10"), Decimal("20")]
        bands = compute_bands(values, drop_non_positive=False)
        assert bands.sample_size == 2
        assert bands.filtered_out == 0

    def test_empty_series_yields_none(self) -> None:
        """空序列三值均为 None 且样本数为 0。"""
        bands = compute_bands([])
        assert bands.high is None and bands.avg is None and bands.low is None
        assert bands.sample_size == 0

    def test_all_negative_yields_none(self) -> None:
        """全为负 PE 时无法计算估值线。"""
        bands = compute_bands([Decimal("-1"), Decimal("-2")])
        assert bands.high is None
        assert bands.sample_size == 0
        assert bands.filtered_out == 2

    def test_invalid_percentile_order_raises(self) -> None:
        """低估分位不得大于等于高估分位。"""
        with pytest.raises(ValueError):
            compute_bands([Decimal("1")], high_percentile=Decimal("0.2"), low_percentile=Decimal("0.8"))

    def test_as_dict_serializes_decimal_to_str(self) -> None:
        """序列化后数值为字符串，避免前端浮点精度损失。"""
        bands = compute_bands([Decimal(i) for i in range(1, 11)])
        payload = bands.as_dict()
        assert payload["high"] == "8.2000"
        assert payload["avg"] == "5.5000"
        assert payload["low"] == "2.8000"
        assert isinstance(payload["high"], str)

    def test_band_triple_is_frozen(self) -> None:
        """BandTriple 为不可变值对象。"""
        b = BandTriple(Decimal("1"), Decimal("2"), Decimal("3"), 1, 0)
        with pytest.raises(Exception):
            b.high = Decimal("9")  # type: ignore[misc]


class TestOutlierAndSampling:
    """去极值与抽样：口径变了，数值必须可解释。"""

    def test_iqr_drops_extreme_value(self) -> None:
        """一个远离主体的极高 PE 会被 IQR 剔除，分位不再被它拉飞。"""
        values = [Decimal(str(v)) for v in range(10, 20)] * 8
        values[40] = Decimal("500")
        raw = compute_bands(values, iqr_k=None)
        clean = compute_bands(values, iqr_k=Decimal("1.5"))
        assert clean.sample_size == raw.sample_size - 1
        assert clean.filtered_out == raw.filtered_out + 1
        assert clean.high < raw.high

    def test_iqr_skipped_when_sample_too_small(self) -> None:
        """样本不足 5 个时不去极值，否则会把仅有的点剔光。"""
        bands = compute_bands([Decimal("1"), Decimal("2"), Decimal("900")], iqr_k=Decimal("1.5"))
        assert bands.sample_size == 3

    def test_stride_collapses_on_short_range(self) -> None:
        """区间只有 10 天时，5 日抽样会退化成逐点。"""
        values = [Decimal(str(v)) for v in range(1, 11)]
        assert compute_bands(values, stride=5).sample_size == 10

    def test_stride_keeps_last_value(self) -> None:
        """抽样必须保住最后一点，否则「当前值」会从样本里消失。"""
        values = [Decimal(str(v)) for v in range(1, 1201)]
        sample, _ = build_sample(values, drop_non_positive=True, iqr_k=None, stride=5)
        assert sample and sample[-1] == Decimal("1200")
        assert len(sample) == 240

    def test_filtered_out_counts_only_dirty_samples(self) -> None:
        """剔除数只含无效值与极端值；抽样丢掉的点不算脏数据。

        抽样是口径选择，若也计入剔除，用户会看到「剔除 1200 个」而误以为数据有问题。
        """
        values = [None, Decimal("0")] + [Decimal(str(v)) for v in range(1, 301)]
        bands = compute_bands(values, stride=5, iqr_k=Decimal("1.5"))
        assert bands.filtered_out == 2
        assert bands.sample_size + bands.filtered_out < len(values)


class TestCurrentStats:
    """当前分位与 z 值。"""

    def test_percentile_extremes(self) -> None:
        """最小值 0%、最大值 100%。"""
        xs = [Decimal(str(v)) for v in range(1, 11)]
        assert percentile_of(xs[0], xs) == Decimal("0.0000")
        assert percentile_of(xs[-1], xs) == Decimal("1.0000")

    def test_percentile_clamped_outside_sample(self) -> None:
        """当前值落在样本之外时不得越界到 1 以上。"""
        xs = [Decimal(str(v)) for v in range(1, 11)]
        assert percentile_of(Decimal("99"), xs) == Decimal("1.0000")
        assert percentile_of(Decimal("-99"), xs) == Decimal("0.0000")

    def test_percentile_requires_two_samples(self) -> None:
        """单样本没有分位可言。"""
        assert percentile_of(Decimal("1"), [Decimal("1")]) is None

    def test_zscore_matches_definition(self) -> None:
        """z = (x - 均值) / 样本标准差。"""
        xs = [Decimal(str(v)) for v in range(1, 11)]
        # 均值 5.5，样本标准差 3.0277
        assert zscore(Decimal("5.5"), xs) == Decimal("0.00")
        assert zscore(Decimal("8.5277"), xs) == Decimal("1.00")

    def test_zscore_none_when_flat(self) -> None:
        """标准差为 0 时不给 z 值，避免除零后返回 -0 或 inf。"""
        assert zscore(Decimal("5"), [Decimal("5"), Decimal("5")]) is None


class TestNormalMethod:
    """均值±kσ 对照口径。"""

    def test_bands_are_symmetric_around_mean(self) -> None:
        """上下轨相对均值对称，跨度等于 2kσ。"""
        values = [Decimal(str(v)) for v in range(1, 101)]
        bands = compute_bands_normal(values, sigma_k=Decimal("1.5"), iqr_k=None)
        assert bands.avg == Decimal("50.5000")
        assert (bands.high - bands.avg) == (bands.avg - bands.low)

    def test_invalid_sigma_rejected(self) -> None:
        """倍数必须为正。"""
        with pytest.raises(ValueError):
            compute_bands_normal([Decimal("1")], sigma_k=Decimal("0"))

    def test_empty_returns_none(self) -> None:
        """空样本返回空带，不抛异常。"""
        bands = compute_bands_normal([])
        assert bands.high is None and bands.sample_size == 0
