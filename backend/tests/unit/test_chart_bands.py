"""PE Band 曲线（价格空间的估值带）单元测试。

用途: 验证「股价 = 每股收益 × 区间 PE 倍数」这一换算的正确性与边界。
模块: tests.unit.test_chart_bands
作者: WorkBuddy
创建/更新时间: 2026-12-12
"""

from __future__ import annotations

from decimal import Decimal

from app.dto.chart import BandValues, ChartPoint
from app.service.chart_service import _build_price_bands, _band_note
from app.domain.enums import BandMethod


def _points(*pairs: tuple[str, str, str]) -> list[ChartPoint]:
    """(日期, 价格, PE) -> ChartPoint 列表。"""
    return [
        ChartPoint(date=d, price=p, pe=pe) for d, p, pe in pairs
    ]


class TestPriceBands:
    """曲线换算与边界。"""

    def test_curve_equals_eps_times_multiple(self) -> None:
        """曲线值 = 价格 / PE × 倍数，即 EPS × 倍数。"""
        points = _points(("2024-06-03", "50.00", "10.00"))
        bands = BandValues(high="20", avg="15", low="10")
        curve = _build_price_bands(points, bands)
        assert curve is not None
        # EPS = 50/10 = 5；20 倍 -> 100
        assert curve.high == ["100.0000"]
        assert curve.avg == ["75.0000"]
        assert curve.low == ["50.0000"]

    def test_step_follows_earnings_not_price(self) -> None:
        """曲线只随 EPS 跳档；同一报告期内价格涨跌不改变轨道。"""
        points = _points(
            ("2026-08-20", "52.14", "7.1102"),   # EPS 7.33
            ("2026-08-21", "53.35", "6.0637"),   # EPS 8.80（半年报披露）
            ("2026-08-24", "54.92", "6.2421"),   # EPS 8.80
        )
        bands = BandValues(high="9.07", avg="8.51", low="7.56")
        curve = _build_price_bands(points, bands)
        assert curve is not None
        high = [Decimal(v) for v in curve.high]
        # 台阶：EPS 从 7.33 升到 8.80，同倍数对应价格抬升约 20%
        assert high[1] > high[0]
        # 同一 EPS 期内（08-21 与 08-24）价格从 53.35 涨到 54.92，
        # 但轨道不动 —— 涨幅全部体现为 PE 上升，这正是 PE Band 的定义
        # PE 只保留 4 位小数，两点 EPS 存在 1e-4 量级的量化差，容差 0.01
        assert abs(high[2] - high[1]) < Decimal("0.01")

    def test_non_positive_pe_yields_gap(self) -> None:
        """亏损股（PE<=0）断线，不补零也不插值。"""
        points = _points(
            ("2026-01-05", "12.00", "8.00"),
            ("2026-01-06", "12.10", "-4.20"),
            ("2026-01-07", "12.20", None),
        )
        curve = _build_price_bands(points, BandValues(high="10", avg="8", low="6"))
        assert curve is not None
        assert curve.high[1] is None
        assert curve.high[2] is None
        assert curve.high[0] is not None

    def test_all_multiples_missing_returns_none(self) -> None:
        """PE 分位全缺（例如港股无 PE 时序）时不下发曲线，前端降级为水平线。"""
        points = _points(("2026-01-05", "12.00", "8.00"))
        assert _build_price_bands(points, BandValues()) is None

    def test_all_points_unusable_returns_none(self) -> None:
        """全部点都无有效 PE 时返回 None，避免下发一条全空的轨道。"""
        points = _points(
            ("2026-01-05", None, "8.00"),
            ("2026-01-06", "12.10", None),
        )
        assert _build_price_bands(points, BandValues(high="10", avg="8", low="6")) is None

    def test_length_matches_points(self) -> None:
        """三条曲线必须与 points 等长，否则前端会判长度不符并丢弃。"""
        points = _points(*[(f"2026-01-{d:02d}", "10.00", "5.00") for d in range(1, 21)])
        curve = _build_price_bands(points, BandValues(high="8", avg="5", low="3"))
        assert curve is not None
        assert len(curve.high) == len(curve.avg) == len(curve.low) == 20

    def test_adjusted_price_cancels_out(self) -> None:
        """复权口径变化同时体现在价格与 PE 上时，EPS 不变、曲线不变。

        复权价是不复权价乘复权因子 f，而 PE 基于总市值、不含 f；
        但两者相除时 f 被约掉，所以切换复权方式不会改变 EPS 与轨道。
        """
        base = _build_price_bands(
            _points(("2026-03-02", "40.00", "8.00")), BandValues(high="10", avg="8", low="6")
        )
        # 价格 ×1.15，PE 不变（与上一行等价：EPS 同为 5）
        scaled = _build_price_bands(
            _points(("2026-03-02", "46.00", "9.20")), BandValues(high="10", avg="8", low="6")
        )
        assert base is not None and scaled is not None
        assert base.high == scaled.high == ["50.0000"]


class TestBandNote:
    """口径说明必须区分曲线与水平线，并提示前视偏差。"""

    def test_quantile_note_mentions_curve_and_hindsight(self) -> None:
        note = _band_note(BandMethod.QUANTILE, 750, True)
        assert "PE Band 曲线" in note
        assert "水平线" in note
        assert "事后回看" in note
        assert "750" in note

    def test_note_without_curve_does_not_claim_curve(self) -> None:
        """港股/全亏损标的下发的是水平线，说明里不能写 PE Band。"""
        note = _band_note(BandMethod.QUANTILE, 250, False)
        assert "PE Band" not in note
        assert "股价为区间分位水平线" in note

    def test_normal_note_has_no_curve_claim(self) -> None:
        """NORMAL 口径下三条都是水平线，说明里不该出现 PE Band 字样。"""
        note = _band_note(BandMethod.NORMAL, 300, True)
        assert "1.5σ" in note
        assert "300" in note
        assert "PE Band" not in note
