"""`.env` 的安全读写（保留注释与未知键、原子替换）。

为什么单独抽出来:
    数据库连接管理与配置导入都要改 ``.env``。两处各写一份实现迟早漂移
    （一边记得加引号、另一边忘了），因此收敛到本模块。

约定:
    - 只替换传入的键，其余行（含注释、空行）原样保留；
    - 同名键重复出现时只保留第一处，避免旧值在后面覆盖新值；
    - 值统一双引号包裹并转义，密码含空格 / ``#`` / 引号也不会被误解析；
    - 先写 ``.tmp`` 再 ``os.replace``，避免写一半断电留下残缺文件。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, Iterable

_ENV_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")


def quote_env(value: str) -> str:
    """给值加双引号并转义反斜杠与双引号。

    Raises:
        ValueError: 值里含换行或 NUL —— ``.env`` 是逐行格式，写进去会被解析成
            跨行条目，把后面的键吃掉。数据库密码/地址里出现换行本身就是错误输入，
            直接拒绝比「想办法转义」更不容易出错。
    """
    text = str(value)
    if any(ch in text for ch in ("\n", "\r", "\0")):
        raise ValueError("配置值不能包含换行或控制字符")
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def read_env(path: Path) -> Dict[str, str]:
    """读取 ``.env`` 为字典（文件不存在返回空字典）。"""
    from dotenv import dotenv_values

    if not Path(path).is_file():
        return {}
    return {k: (v or "") for k, v in dotenv_values(path).items()}


def write_env(path: Path, updates: Dict[str, str], order: Iterable[str] = ()) -> None:
    """把 ``updates`` 合并进 ``.env``。

    Args:
        path: 目标文件。
        updates: 键 → 已格式化好的值（调用方决定是否加引号）。
        order: 追加新键时的顺序；未列出的键按 ``updates`` 原顺序追加。
    """
    path = Path(path)
    # 兜底：调用方可能直接传裸值，含换行就会写出跨行条目，把后续的键顶掉
    for key, value in updates.items():
        if any(ch in str(value) for ch in ("\n", "\r", "\0")):
            raise ValueError(f"{key} 的值不能包含换行或控制字符")
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []

    result = []
    seen = set()
    for line in lines:
        match = _ENV_LINE.match(line)
        if match and match.group(1) in updates:
            key = match.group(1)
            if key not in seen:
                result.append(f"{key}={updates[key]}")
                seen.add(key)
            continue
        result.append(line)

    for key in list(order) + [k for k in updates if k not in set(order)]:
        if key in updates and key not in seen:
            result.append(f"{key}={updates[key]}")

    body = "\n".join(result).rstrip("\n") + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)
