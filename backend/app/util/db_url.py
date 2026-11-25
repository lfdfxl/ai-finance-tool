"""数据库连接串构造与脱敏（配置与连接测试共用）。

模块: util.db_url
作者: WorkBuddy
创建/更新时间: 2026-11-25
依赖: 标准库

约定:
    - 密码与用户名一律 ``quote_plus``，避免 ``@ : / #`` 破坏连接串；
    - MySQL 固定 ``utf8mb4``，避免中文与 emoji 写入失败；
    - 本模块只拼串，不建立连接、不读写文件。
"""

from __future__ import annotations

from typing import Iterable
from urllib.parse import quote

#: 支持的后端
SUPPORTED_BACKENDS = ("sqlite", "mysql", "postgresql")

#: 各后端默认端口
DEFAULT_PORTS = {"mysql": 3306, "postgresql": 5432}

#: 各后端使用的 DBAPI 驱动
DRIVERS = {"mysql": "mysql+pymysql", "postgresql": "postgresql+psycopg"}

#: SQLite 默认文件
DEFAULT_SQLITE_PATH = "./data/affin.db"


def build_database_url(
    backend: str,
    *,
    host: str = "",
    port: int = 0,
    name: str = "",
    user: str = "",
    password: str = "",
    sqlite_path: str = "",
) -> str:
    """按后端类型拼出 SQLAlchemy 连接串。

    Args:
        backend: ``sqlite`` / ``mysql`` / ``postgresql``。
        host: 数据库地址（MySQL/PG 必填）。
        port: 端口，0 表示用后端默认端口。
        name: 库名；SQLite 时可当作文件路径。
        user: 用户名。
        password: 明文密码（仅用于拼串，调用方负责不落日志）。
        sqlite_path: SQLite 文件路径（优先于 ``name``）。

    Returns:
        可直接交给 ``create_engine`` 的连接串。

    Raises:
        ValueError: 后端不支持，或 MySQL/PG 缺少必填项。

    Example:
        >>> build_database_url("sqlite", sqlite_path="./data/affin.db")
        'sqlite:///./data/affin.db'
    """
    kind = (backend or "sqlite").strip().lower()
    if kind not in SUPPORTED_BACKENDS:
        raise ValueError(f"不支持的数据库类型: {backend!r}")

    if kind == "sqlite":
        return f"sqlite:///{sqlite_path or name or DEFAULT_SQLITE_PATH}"

    missing = [
        label
        for label, value in (("地址", host), ("库名", name), ("用户名", user))
        if not str(value).strip()
    ]
    if missing:
        raise ValueError("缺少连接参数: " + "、".join(missing))

    driver = DRIVERS[kind]
    real_port = int(port) if port else DEFAULT_PORTS[kind]
    # 注意：userinfo 必须用 quote 而不是 quote_plus —— 后者把空格编成 "+"，
    # 而 URL 的 userinfo 里 "+" 是字面加号，SQLAlchemy 不会还原成空格，密码会错。
    url = (
        f"{driver}://{quote(str(user).strip(), safe='')}:{quote(str(password), safe='')}"
        f"@{str(host).strip()}:{real_port}/{str(name).strip()}"
    )
    if kind == "mysql":
        url += "?charset=utf8mb4"
    return url


def detect_kind(url: str) -> str:
    """从连接串推断后端类型。

    Args:
        url: SQLAlchemy 连接串。

    Returns:
        ``sqlite`` / ``mysql`` / ``postgresql`` / ``other``。
    """
    low = (url or "").lower()
    for kind in ("sqlite", "mysql", "postgresql"):
        if low.startswith(kind):
            return kind
    return "other"


def mask_url(url: str) -> str:
    """隐藏连接串中的密码，用于日志与接口回显。

    Args:
        url: 原始连接串。

    Returns:
        形如 ``mysql+pymysql://root:******@host:3306/db`` 的脱敏串。
    """
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    cred, host = rest.rsplit("@", 1)
    if ":" not in cred:
        return url
    user = cred.split(":", 1)[0]
    return f"{scheme}://{user}:******@{host}"


def missing_fields(backend: str, host: str, name: str, user: str) -> Iterable[str]:
    """返回 MySQL/PG 缺失的必填字段名（SQLite 恒为空）。"""
    if (backend or "sqlite").lower() == "sqlite":
        return ()
    pairs = (("host", host), ("name", name), ("user", user))
    return tuple(key for key, value in pairs if not str(value).strip())
