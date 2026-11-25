"""测试并发度计算。

并发 worker 数取宿主机逻辑处理器数（含超线程）的三分之二，向下取整，
且至少 1 个。向下取整保证「不超过 2/3」这一约束严格成立。

Windows / Linux 的 ``os.cpu_count()`` 都返回逻辑处理器数（含超线程），
正是这里要的基数。
"""

from __future__ import annotations

import os

#: 并发上限占逻辑核心数的比例
MAX_RATIO = 2 / 3


def worker_count(cpu_count: int | None = None) -> int:
    """返回本机应使用的 pytest-xdist worker 数。

    Args:
        cpu_count: 逻辑核心数；``None`` 时读取 ``os.cpu_count()``。

    Returns:
        至少为 1 的整数，且不超过逻辑核心数的三分之二。
    """
    if cpu_count is None:
        cpu_count = os.cpu_count() or 1
    return max(1, int(cpu_count * MAX_RATIO))
