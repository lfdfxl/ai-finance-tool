"""数据库连接管理服务（仅管理端口使用）。

职责:
    读取当前生效的连接配置、测试 MySQL/PostgreSQL 连通性、把新配置写回本地
    ``backend/.env``（重启后生效）。

安全:
    - 密码只写不读：接口只回 ``hasPassword`` 与脱敏后的连接串；
    - 连接串、异常信息在返回前都会抹掉密码；
    - 本服务不把连接参数写入数据库，也不下发到 public 端口。
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import dotenv_values
from sqlalchemy import create_engine, text

from app.config import BACKEND_ROOT, Settings, get_settings
from app.dto.db_admin import DbConfigRequest
from app.util.db_url import (
    DEFAULT_PORTS,
    DEFAULT_SQLITE_PATH,
    build_database_url,
    detect_kind,
    mask_url,
    missing_fields,
)

#: 归本服务管理的 .env 键；写入时只替换这些，其余原样保留
ENV_KEYS = (
    "DB_BACKEND",
    "DB_HOST",
    "DB_PORT",
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DATABASE_URL",
)

_ENV_LINE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _quote_env(value: str) -> str:
    """给 .env 值加双引号：密码可能含空格 / # / 引号，统一引号包裹最稳。"""
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


class DbAdminService:
    """数据库连接配置的读、测、写。"""

    def __init__(self, env_path: Optional[Path] = None) -> None:
        self.env_path = env_path or (BACKEND_ROOT / ".env")

    # ------------------------------------------------------------------ 读取

    def describe(self, settings: Optional[Settings] = None) -> Dict[str, Any]:
        """返回当前生效配置（脱敏）与是否存在待重启的改动。"""
        current = settings or get_settings()
        pending = self._pending()
        return {
            "backend": current.db_backend,
            "detectedKind": detect_kind(current.database_url),
            "host": current.db_host,
            "port": current.db_port or DEFAULT_PORTS.get(current.db_backend, 0),
            "name": current.db_name or (str(current.sqlite_path) if current.db_kind == "sqlite" else ""),
            "user": current.db_user,
            "hasPassword": bool(current.db_password.get_secret_value()),
            "databaseUrl": mask_url(current.database_url),
            "envPath": str(self.env_path),
            "supported": ["sqlite", "mysql", "postgresql"],
            "defaultPorts": DEFAULT_PORTS,
            "sqliteDefaultPath": DEFAULT_SQLITE_PATH,
            "restartRequired": pending is not None,
            "pending": pending,
        }

    # ------------------------------------------------------------------ 测试

    def test(self, req: DbConfigRequest) -> Dict[str, Any]:
        """用提交的参数试连一次，不保存任何配置。"""
        try:
            url = build_database_url(
                req.backend,
                host=req.host,
                port=req.port,
                name=req.name,
                user=req.user,
                password=req.password,
                sqlite_path=req.name,
            )
        except ValueError as exc:
            return {"ok": False, "message": str(exc), "latencyMs": 0}

        if req.backend == "sqlite":
            return {
                "ok": True,
                "message": "SQLite 使用本地文件，无需网络连接",
                "latencyMs": 0,
                "databaseUrl": url,
            }

        start = time.perf_counter()
        engine = None
        try:
            engine = create_engine(
                url, pool_pre_ping=True, connect_args={"connect_timeout": 5}
            )
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception as exc:  # noqa: BLE001 - 连接失败原因需要原样回给管理员
            return {
                "ok": False,
                "message": self._safe_error(exc, req.password),
                "latencyMs": int((time.perf_counter() - start) * 1000),
            }
        finally:
            if engine is not None:
                engine.dispose()
        return {
            "ok": True,
            "message": "连接成功",
            "latencyMs": int((time.perf_counter() - start) * 1000),
            "databaseUrl": mask_url(url),
        }

    # ------------------------------------------------------------------ 保存

    def save(self, req: DbConfigRequest) -> Dict[str, Any]:
        """把配置写入本地 .env（重启生效），返回待生效状态。"""
        missing = missing_fields(req.backend, req.host, req.name, req.user)
        if missing:
            raise ValueError("缺少连接参数: " + "、".join(missing))

        if req.backend == "sqlite":
            path = req.name.strip() or DEFAULT_SQLITE_PATH
            updates = {
                "DB_BACKEND": "sqlite",
                "DB_HOST": "",
                "DB_PORT": "",
                "DB_NAME": "",
                "DB_USER": "",
                "DB_PASSWORD": "",
                "DATABASE_URL": build_database_url("sqlite", sqlite_path=path),
            }
        else:
            # 密码留空表示沿用 .env 里的旧密码（界面不回显密码，避免误清空）
            password = req.password or self._env_values().get("DB_PASSWORD", "")
            url = build_database_url(
                req.backend,
                host=req.host,
                port=req.port,
                name=req.name,
                user=req.user,
                password=password,
            )
            updates = {
                "DB_BACKEND": req.backend,
                "DB_HOST": req.host.strip(),
                "DB_PORT": str(req.port or DEFAULT_PORTS[req.backend]),
                "DB_NAME": req.name.strip(),
                "DB_USER": req.user.strip(),
                # 密码必须引号包裹：特殊字符不进注释语义
                "DB_PASSWORD": _quote_env(password),
                # 以 DB_* 为准，这里留空避免误读旧库地址
                "DATABASE_URL": "",
            }

        self._write_env(updates)
        return {
            "saved": True,
            "restartRequired": True,
            "envPath": str(self.env_path),
            "databaseUrl": mask_url(updates["DATABASE_URL"] or ""),
        }

    # ------------------------------------------------------------------ 内部

    def _env_values(self) -> Dict[str, str]:
        """读取 .env 中的值（文件不存在返回空字典）。"""
        if not self.env_path.is_file():
            return {}
        raw = dotenv_values(self.env_path)
        return {k: (v or "") for k, v in raw.items()}

    def _pending(self) -> Optional[Dict[str, Any]]:
        """.env 与当前进程配置不一致时，返回待生效的那份配置。"""
        env = self._env_values()
        if not env:
            return None
        current = get_settings()
        backend = (env.get("DB_BACKEND") or "sqlite").strip().lower()
        if backend not in ("sqlite", "mysql", "postgresql"):
            backend = "sqlite"
        try:
            env_port = int(env.get("DB_PORT") or 0)
        except ValueError:
            env_port = 0
        pending = {
            "backend": backend,
            "host": env.get("DB_HOST", ""),
            "port": env_port,
            "name": env.get("DB_NAME", ""),
            "user": env.get("DB_USER", ""),
            "hasPassword": bool(env.get("DB_PASSWORD")),
        }
        same = (
            pending["backend"] == current.db_backend
            and pending["host"] == current.db_host
            and pending["port"] == current.db_port
            and pending["name"] == current.db_name
            and pending["user"] == current.db_user
        )
        return None if same else pending

    def _write_env(self, updates: Dict[str, str]) -> None:
        """把 updates 合并进 .env：替换同名键、保留其余行、原子写入。"""
        lines = []
        if self.env_path.is_file():
            lines = self.env_path.read_text(encoding="utf-8").splitlines()

        result = []
        seen = set()
        for line in lines:
            match = _ENV_LINE.match(line)
            if match and match.group(1) in updates:
                key = match.group(1)
                if key not in seen:
                    result.append(f"{key}={updates[key]}")
                    seen.add(key)
                # 重复键直接丢弃，避免后写入的旧值覆盖
                continue
            result.append(line)

        for key in ENV_KEYS:
            if key in updates and key not in seen:
                result.append(f"{key}={updates[key]}")

        body = "\n".join(result).rstrip("\n") + "\n"
        self.env_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.env_path.with_name(self.env_path.name + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, self.env_path)

    @staticmethod
    def _safe_error(exc: Exception, password: str) -> str:
        """异常信息脱敏并截断，避免把密码回显到前端。"""
        message = str(exc) or exc.__class__.__name__
        if password:
            message = message.replace(password, "******")
        return message[:300]
