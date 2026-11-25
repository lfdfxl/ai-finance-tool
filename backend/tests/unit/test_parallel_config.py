"""并发度计算的单元测试。

约束：worker 数 = 宿主机逻辑核心（含超线程）的 2/3，向下取整，至少 1。
"""

from tests._parallel import MAX_RATIO, worker_count


def test_two_thirds_floor():
    assert worker_count(12) == 8
    assert worker_count(16) == 10
    assert worker_count(8) == 5
    assert worker_count(6) == 4
    assert worker_count(4) == 2


def test_never_below_one():
    assert worker_count(1) == 1
    assert worker_count(0) == 1
    assert worker_count(-4) == 1


def test_never_exceeds_two_thirds():
    # 下限 1 是硬约束：单核机器上也必须能跑（没有 0.67 个进程）
    for cpus in range(1, 257):
        assert worker_count(cpus) <= max(1, cpus * MAX_RATIO), f"cpu={cpus} 超出 2/3 上限"


def test_default_reads_host_cpu_count():
    import os

    expected = max(1, int((os.cpu_count() or 1) * MAX_RATIO))
    assert worker_count() == expected
