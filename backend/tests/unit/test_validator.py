"""路径与日期校验单元测试。

用途: 验证证券代码与日期解析的边界行为。
模块: tests.unit.test_validator
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from datetime import date

import pytest

from app.domain.enums import Market
from app.errors import InvalidParamError
from app.util.validator import (
    clean_validation_message,
    parse_date,
    parse_optional_date,
    validate_code,
)


class TestValidateCode:
    """证券代码校验。"""

    @pytest.mark.parametrize("code", ["600519", "000001", "300750", "688981", "430047"])
    def test_accepts_six_digit_a_share(self, code: str) -> None:
        """6 位纯数字 A 股代码通过。"""
        assert validate_code(Market.A_SHARE, code) == code

    @pytest.mark.parametrize("code", ["00700", "00939", "09988", "00001"])
    def test_accepts_five_digit_hk(self, code: str) -> None:
        """5 位纯数字港股代码通过。"""
        assert validate_code(Market.HK, code) == code

    def test_strips_market_suffix(self) -> None:
        """容忍携带市场后缀的写法。"""
        assert validate_code(Market.A_SHARE, "600519.SH") == "600519"
        assert validate_code(Market.HK, "00700.HK") == "00700"

    def test_is_case_insensitive_for_suffix(self) -> None:
        """后缀大小写不敏感。"""
        assert validate_code(Market.A_SHARE, "600519.sh") == "600519"

    def test_rejects_wrong_length(self) -> None:
        """长度不符时抛 InvalidParamError。"""
        with pytest.raises(InvalidParamError):
            validate_code(Market.A_SHARE, "60051")
        with pytest.raises(InvalidParamError):
            validate_code(Market.HK, "700")

    def test_rejects_non_digit(self) -> None:
        """非纯数字抛 InvalidParamError。"""
        with pytest.raises(InvalidParamError):
            validate_code(Market.A_SHARE, "60051A")

    def test_rejects_empty(self) -> None:
        """空值抛异常。"""
        with pytest.raises(InvalidParamError):
            validate_code(Market.A_SHARE, "")


class TestParseDate:
    """日期解析。"""

    def test_accepts_iso(self) -> None:
        """标准 ISO 日期通过。"""
        assert parse_date("2026-09-15") == date(2026, 9, 15)

    @pytest.mark.parametrize("bad", ["2026/09/15", "20260915", "2026-9-15", "", "abc", "2026-13-01"])
    def test_rejects_invalid(self, bad: str) -> None:
        """非标准或非法日期被拒绝。"""
        with pytest.raises(InvalidParamError):
            parse_date(bad)

    def test_optional_none(self) -> None:
        """可选日期为空时返回 None。"""
        assert parse_optional_date(None) is None
        assert parse_optional_date("") is None
        assert parse_optional_date("2026-01-01") == date(2026, 1, 1)


class TestCleanValidationMessage:
    """校验异常文案压缩。"""

    def test_plain_exception_passthrough(self) -> None:
        """非 pydantic 异常直接返回字符串。"""
        assert clean_validation_message(ValueError("boom")) == "boom"

    def test_pydantic_error_is_compact(self) -> None:
        """pydantic 校验错误被压缩，不回显 input_value。"""
        from pydantic import BaseModel, Field, ValidationError

        class M(BaseModel):
            n: int = Field(ge=10)

        try:
            M(n=1)
        except ValidationError as exc:
            msg = clean_validation_message(exc)
            assert "n" in msg
            assert "input_value" not in msg
            assert "pydantic.dev" not in msg
        else:  # pragma: no cover
            pytest.fail("应当抛出 ValidationError")
