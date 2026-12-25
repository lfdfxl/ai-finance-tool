"""Decimal 列类型与 ORM 精度往返测试。

用途: 证明 SQLite 存取不失精度（不用 float）。
模块: tests.unit.test_db_types
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.types import DecimalText, ScaledDecimal
from app.domain.models import Base, DailyMetric, Stock


@pytest.fixture()
def session(tmp_path) -> Session:
    """构造一个临时 SQLite 会话。"""
    engine = create_engine(f"sqlite:///{(tmp_path / 'decimal.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


class TestDecimalText:
    """DecimalText 的绑定与还原。"""

    def test_roundtrip_preserves_precision(self) -> None:
        """经典浮点陷阱 0.1 + 0.2 必须精确往返。"""
        col = DecimalText(scale=4)
        assert col.process_result_value(col.process_bind_param(Decimal("0.1"), None), None) == Decimal("0.1")
        assert col.process_result_value(col.process_bind_param(Decimal("0.2"), None), None) == Decimal("0.2")

    def test_quantizes_to_scale(self) -> None:
        """超出精度的值按 ROUND_HALF_UP 量化。"""
        col = DecimalText(scale=2)
        assert col.process_bind_param(Decimal("1.005"), None) == "1.01"
        assert col.process_bind_param(Decimal("1.004"), None) == "1.00"

    def test_none_passthrough(self) -> None:
        """空值透传。"""
        col = DecimalText(scale=4)
        assert col.process_bind_param(None, None) is None
        assert col.process_result_value(None, None) is None

    def test_stored_as_text(self) -> None:
        """绑定结果为字符串（落库到 TEXT 列）。"""
        col = DecimalText(scale=4)
        assert isinstance(col.process_bind_param(Decimal("9.4"), None), str)

    def test_rejects_unparseable(self) -> None:
        """不可解析的值抛 ValueError，不静默写脏数据。"""
        col = DecimalText(scale=4)
        with pytest.raises(ValueError):
            col.process_bind_param("not-a-number", None)


class TestScaledDecimal:
    """定标整数列的精确往返与边界。"""

    def test_roundtrip_six_decimals_and_negative(self) -> None:
        col = ScaledDecimal(scale=6)
        for text in ("12.345678", "-3732650.640913", "0.503800", "0", "-0.000001"):
            bound = col.process_bind_param(Decimal(text), None)
            assert isinstance(bound, int)
            assert col.process_result_value(bound, None) == Decimal(text)

    def test_large_total_mv_cents(self) -> None:
        """总市值上限万亿级（13 位整数 + 2 位小数）不能溢出或丢分。"""
        col = ScaledDecimal(scale=2)
        value = Decimal("4133238759558.61")
        bound = col.process_bind_param(value, None)
        assert bound == 413323875955861
        assert col.process_result_value(bound, None) == value

    def test_quantizes_half_up(self) -> None:
        col = ScaledDecimal(scale=2)
        assert col.process_bind_param(Decimal("1.005"), None) == 101
        assert col.process_bind_param(Decimal("-1.005"), None) == -101
        assert col.process_bind_param(Decimal("1.004"), None) == 100

    def test_none_and_empty_passthrough(self) -> None:
        col = ScaledDecimal(scale=6)
        assert col.process_bind_param(None, None) is None
        assert col.process_bind_param("", None) is None
        assert col.process_result_value(None, None) is None

    def test_accepts_string_input(self) -> None:
        """数据源/JSON 传入字符串也应精确落成整数。"""
        col = ScaledDecimal(scale=6)
        assert col.process_bind_param("5.188414", None) == 5188414

    def test_rejects_unparseable(self) -> None:
        col = ScaledDecimal(scale=6)
        with pytest.raises(ValueError):
            col.process_bind_param("not-a-number", None)
        with pytest.raises(ValueError):
            ScaledDecimal(scale=-1)

    @pytest.mark.parametrize("text", ["NaN", "Infinity", "-Infinity", "sNaN"])
    def test_rejects_non_finite(self, text: str) -> None:
        """NaN/Infinity 不能进入定标整数列（否则 int() 抛 OverflowError 或静默出错）。"""
        col = ScaledDecimal(scale=6)
        with pytest.raises(ValueError):
            col.process_bind_param(Decimal(text), None)

    def test_rejects_64bit_overflow(self) -> None:
        """超出有符号 64 位整数范围时给出明确 ValueError，而不是数据库报错。"""
        col = ScaledDecimal(scale=6)
        with pytest.raises(ValueError, match="64 位"):
            col.process_bind_param(Decimal("9223372036855"), None)
        # 边界内最大值可正常绑定
        assert col.process_bind_param(Decimal("9223372036854.775807"), None) == (1 << 63) - 1


class TestOrmRoundtrip:
    """通过 ORM 的端到端精度验证。"""

    def test_metrics_survive_roundtrip(self, session: Session) -> None:
        """写入并读回后 Decimal 完全一致。"""
        stock = Stock(market="A_SHARE", code="600519", name="贵州茅台", currency="CNY")
        session.add(stock)
        session.flush()

        row = DailyMetric(
            stock_id=stock.id,
            trade_date=datetime(2026, 9, 15),
            close_price=Decimal("1650.1234"),
            adjusted_close=Decimal("1600.9876"),
            pe_ttm=Decimal("30.5555"),
            pb_mrq=Decimal("8.1234"),
            source="test",
            is_sample=False,
        )
        session.add(row)
        session.commit()
        session.expunge_all()

        loaded = session.execute(select(DailyMetric)).scalar_one()
        assert loaded.close_price == Decimal("1650.1234")
        assert loaded.adjusted_close == Decimal("1600.9876")
        assert loaded.pe_ttm == Decimal("30.5555")
        assert loaded.pb_mrq == Decimal("8.1234")
        assert isinstance(loaded.pe_ttm, Decimal)

    def test_negative_pe_is_preserved(self, session: Session) -> None:
        """亏损股的负 PE 应原样保存，不被归零。"""
        stock = Stock(market="A_SHARE", code="000001", name="测试", currency="CNY")
        session.add(stock)
        session.flush()
        session.add(DailyMetric(
            stock_id=stock.id, trade_date=datetime(2026, 1, 5),
            close_price=Decimal("10"), adjusted_close=Decimal("10"),
            pe_ttm=Decimal("-12.3456"), pb_mrq=Decimal("0.8"),
            source="test", is_sample=False,
        ))
        session.commit()
        session.expunge_all()
        loaded = session.execute(select(DailyMetric)).scalar_one()
        assert loaded.pe_ttm == Decimal("-12.3456")

    def test_unique_constraint_blocks_duplicate_day(self, session: Session) -> None:
        """(stock_id, trade_date) 唯一约束生效。"""
        stock = Stock(market="A_SHARE", code="600036", name="招商银行", currency="CNY")
        session.add(stock)
        session.flush()
        for _ in range(2):
            session.add(DailyMetric(
                stock_id=stock.id, trade_date=datetime(2026, 1, 6),
                close_price=Decimal("38"), source="test", is_sample=False,
            ))
        with pytest.raises(Exception):
            session.commit()
        session.rollback()

    def test_stock_unique_market_code(self, session: Session) -> None:
        """(market, code) 唯一约束生效。"""
        session.add(Stock(market="HK", code="00700", name="腾讯控股", currency="HKD"))
        session.flush()
        session.add(Stock(market="HK", code="00700", name="重复", currency="HKD"))
        with pytest.raises(Exception):
            session.commit()
        session.rollback()
