"""SQLAlchemy 自定义列类型。

用途: 在 SQLite 上安全地存放 Decimal，避免浮点精度丢失。
模块: db.types
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: sqlalchemy

背景:
    SQLite 无原生 DECIMAL 类型，SQLAlchemy 的 ``Numeric`` 在 SQLite 上
    默认以 REAL(float) 存取，会导致 0.1 + 0.2 类精度问题，违反
    「金额、价格、PE、PB 禁止浮点直接计算」的强制规则。
    因此本模块把 Decimal 序列化为定长字符串写入 TEXT 列，
    读出时再还原为 Decimal，保证二进制层面的精确往返。
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Optional

from sqlalchemy import String
from sqlalchemy.types import TypeDecorator


class DecimalText(TypeDecorator):
    """以 TEXT 存储 Decimal 的列类型。

    Args:
        scale: 小数位精度，写入时按 ROUND_HALF_UP 量化。
        length: TEXT 列长度上限。

    Example:
        >>> import sqlalchemy as sa
        >>> col = sa.Column("close_price", DecimalText(scale=4))
    """

    impl = String
    cache_ok = True

    def __init__(self, scale: int = 6, length: int = 64) -> None:
        self.scale = scale
        self.quantum = Decimal(1).scaleb(-scale)
        super().__init__(length=length)

    def process_bind_param(self, value: Any, dialect: Any) -> Optional[str]:
        """Python -> DB：Decimal/str/int/float 统一量化为定长字符串。

        注意: float 入口仅为兼容测试与 JSON 解析，入库前立即转 Decimal，
        后续所有计算都在 Decimal 上进行。
        """
        if value is None or value == "":
            return None
        try:
            dec = value if isinstance(value, Decimal) else Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError(f"无法转换为 Decimal 的数值: {value!r}") from None
        return str(dec.quantize(self.quantum, rounding=ROUND_HALF_UP))

    def process_result_value(self, value: Any, dialect: Any) -> Optional[Decimal]:
        """DB -> Python：字符串还原为 Decimal。"""
        if value is None:
            return None
        return Decimal(str(value))

    @property
    def python_type(self) -> type:
        """列对应的 Python 类型。"""
        return Decimal
