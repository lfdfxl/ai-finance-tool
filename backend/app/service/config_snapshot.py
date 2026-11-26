"""应用配置快照：导出、预览、导入。

覆盖范围（能"重装即恢复"的最小集）:
    ① 运行参数（``.env`` 里的非数据库类配置，含 AUTH_SECRET_KEY / 管理员初始密码）；
    ② 数据库连接参数（``DB_*``，便于换机后直连原来的 MySQL / PostgreSQL）；
    ③ 账号与权限：管理员、VIP 账号、角色模块权限、功能开关；
    ④ AI 配置：厂商（API Key 解密后随文件走）、模型、VIP 模型授权。

不含：行情/净值/财报等可回源重建的缓存表——它们体积大且无恢复价值。

安全:
    - 默认把密钥写入文件，但支持"口令封装"：``seal`` 后文件里只有密文，
      口令不落盘、不入库，恢复时必须重新输入；
    - 导入时所有 API Key 用**本机**的 ``AUTH_SECRET_KEY`` 重新加密，
      因此跨机器恢复不会出现"密文解不开"的问题；
    - 接口层只返回统计与告警，不回显任何密钥。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import Boolean, DateTime, Integer, select
from sqlalchemy.orm import Session

from app.config import BACKEND_ROOT, Settings, get_settings
from app.domain.models import (
    AiProviderRow,
    Base,
    FeatureFlagRow,
    RoleModulePermissionRow,
    UserRow,
    VipModelRow,
    VipUserModelRow,
    VipUserRow,
    utcnow,
)
from app.util.config_seal import seal, unseal
from app.util.db_url import mask_url
from app.util.envfile import quote_env, read_env, write_env
from app.util.secretbox import decrypt_secret, encrypt_secret, mask_secret

#: 文件标识与版本；导入时严格校验，避免把别的 JSON 当配置
FORMAT = "affin-config"
VERSION = 1
APP_VERSION = "0.1.0"

#: 导出到 ``.env`` 的运行参数（键名 → Settings 属性名，是否敏感）
ENV_FIELDS: Sequence[Tuple[str, str, bool]] = (
    ("DATA_PROVIDER_CHAIN", "data_provider_chain", False),
    ("GF_SKILLS_APIKEY", "gf_skills_apikey", True),
    ("SEARCH_HISTORY_LIMIT", "search_history_limit", False),
    ("HTTP_TIMEOUT_SECONDS", "http_timeout_seconds", False),
    ("HTTP_MAX_RETRIES", "http_max_retries", False),
    ("LOG_LEVEL", "log_level", False),
    ("ALLOW_SAMPLE_DATA", "allow_sample_data", False),
    ("CORS_ALLOW_ORIGINS", "cors_allow_origins", False),
    ("AUTH_SECRET_KEY", "auth_secret_key", True),
    ("ADMIN_USERNAME", "admin_username", False),
    ("ADMIN_INITIAL_PASSWORD", "admin_initial_password", True),
    ("VIP_DEFAULT_QUOTA_TOTAL", "vip_default_quota_total", False),
    ("VIP_DEFAULT_QUOTA_DAILY", "vip_default_quota_daily", False),
    ("AI_UPSTREAM_TIMEOUT_SECONDS", "ai_upstream_timeout_seconds", False),
)

#: 配置类表：表名、模型、业务主键（缺 id 时用于 upsert）
CONFIG_TABLES: Sequence[Tuple[str, Any, Tuple[str, ...]]] = (
    ("users", UserRow, ("username",)),
    ("role_module_permissions", RoleModulePermissionRow, ("role", "module_key")),
    ("feature_flags", FeatureFlagRow, ("feature_key",)),
    ("model_providers", AiProviderRow, ("vendor", "name")),
    ("vip_users", VipUserRow, ("username",)),
    ("vip_models", VipModelRow, ("model_key",)),
)


class ConfigFormatError(ValueError):
    """文件不是本应用的配置，或版本不支持。"""


def _jsonify(value: Any) -> Any:
    """把数据库值转成 JSON 可序列化的形式。"""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        import base64

        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def _dejsonify(column, value: Any) -> Any:
    """按列类型把 JSON 值还原成数据库值。"""
    if value is None:
        return None
    if isinstance(value, dict) and "__b64__" in value:
        import base64

        return base64.b64decode(value["__b64__"])
    col_type = column.type
    if isinstance(col_type, DateTime) and isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return utcnow()
    if isinstance(col_type, Boolean):
        return bool(value)
    if isinstance(col_type, Integer):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    return value


class ConfigSnapshotService:
    """配置导出 / 预览 / 导入。"""

    def __init__(self, settings: Optional[Settings] = None, env_path: Optional[Path] = None) -> None:
        self.settings = settings or get_settings()
        self.env_path = env_path or (BACKEND_ROOT / ".env")

    # ------------------------------------------------------------------ 导出

    def export(self, session: Session, include_secrets: bool = True, passphrase: str = "") -> Dict[str, Any]:
        """生成配置包（未封装的 envelope）。

        Args:
            session: 数据库会话。
            include_secrets: 是否包含 API Key / 密码。
            passphrase: 非空时整包做口令封装。

        Returns:
            形如 ``{"format","version","exportedAt","encrypted","payload"|"sealed"}`` 的字典。
        """
        payload = {
            "appVersion": APP_VERSION,
            "database": self._database_section(include_secrets),
            "settings": self._settings_section(include_secrets),
            "tables": self._tables_section(session, include_secrets),
        }
        envelope: Dict[str, Any] = {
            "format": FORMAT,
            "version": VERSION,
            "exportedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "encrypted": bool(passphrase),
        }
        if passphrase:
            envelope["sealed"] = seal(payload, passphrase)
        else:
            envelope["payload"] = payload
        return envelope

    def _settings_section(self, include_secrets: bool) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for env_key, attr, secret in ENV_FIELDS:
            value = getattr(self.settings, attr)
            if hasattr(value, "get_secret_value"):
                value = value.get_secret_value()
            if secret and not include_secrets:
                data[env_key] = ""
            else:
                data[env_key] = value
        return data

    def _database_section(self, include_secrets: bool) -> Dict[str, Any]:
        sqlite_path = self.settings.sqlite_path
        return {
            "backend": self.settings.db_backend,
            "host": self.settings.db_host,
            "port": self.settings.db_port,
            "name": self.settings.db_name,
            "user": self.settings.db_user,
            "password": self.settings.db_password.get_secret_value() if include_secrets else "",
            "sqlitePath": str(sqlite_path) if sqlite_path else "",
            "urlHint": mask_url(self.settings.database_url),
        }

    def _tables_section(self, session: Session, include_secrets: bool) -> Dict[str, Any]:
        tables: Dict[str, Any] = {}

        for name, model, _keys in CONFIG_TABLES:
            if name == "model_providers":
                tables[name] = self._providers(session, include_secrets)
                continue
            rows = session.execute(select(model)).scalars().all()
            tables[name] = [self._row_dict(model, row) for row in rows]

        # 模型：把 provider_id 换成可移植的 (vendor, name)
        provider_map = {
            row.id: (row.vendor, row.name)
            for row in session.execute(select(AiProviderRow)).scalars().all()
        }
        models = []
        for row in session.execute(select(VipModelRow)).scalars().all():
            item = self._row_dict(VipModelRow, row)
            item.pop("provider_id", None)
            vendor, provider_name = provider_map.get(row.provider_id, ("", ""))
            item["providerVendor"] = vendor
            item["providerName"] = provider_name
            models.append(item)
        tables["vip_models"] = models

        # 授权表：用 username + model_key 表达，跨机器 id 不同也能对上
        user_map = {
            row.id: row.username
            for row in session.execute(select(VipUserRow)).scalars().all()
        }
        tables["vip_user_models"] = [
            {
                "username": user_map.get(row.vip_user_id, ""),
                "modelKey": row.model_key,
                "grantedAt": _jsonify(row.granted_at),
            }
            for row in session.execute(select(VipUserModelRow)).scalars().all()
            if user_map.get(row.vip_user_id)
        ]
        return tables

    def _providers(self, session: Session, include_secrets: bool) -> List[Dict[str, Any]]:
        result = []
        for row in session.execute(select(AiProviderRow)).scalars().all():
            key = decrypt_secret(row.api_key_enc, self.settings.auth_secret_key)
            result.append({
                "vendor": row.vendor,
                "name": row.name,
                "base_url": row.base_url,
                "apiKey": (key or "") if include_secrets else "",
                "apiKeyHint": row.api_key_hint,
                "enabled": bool(row.enabled),
                "is_local": bool(row.is_local),
                "timeout_seconds": row.timeout_seconds,
                "extra_json": row.extra_json,
            })
        return result

    @staticmethod
    def _row_dict(model, row) -> Dict[str, Any]:
        return {col.name: _jsonify(getattr(row, col.name)) for col in model.__table__.columns}

    # ------------------------------------------------------------------ 解析

    def parse(self, envelope: Dict[str, Any], passphrase: str = "") -> Dict[str, Any]:
        """校验 envelope 并取出 payload。

        Args:
            envelope: 前端提交的 JSON。
            passphrase: 加密包的口令。

        Returns:
            payload 字典。

        Raises:
            ConfigFormatError: 格式/版本不符。
            ValueError: 口令错误。
        """
        if not isinstance(envelope, dict) or envelope.get("format") != FORMAT:
            raise ConfigFormatError("不是本应用导出的配置文件")
        if int(envelope.get("version") or 0) != VERSION:
            raise ConfigFormatError(f"配置文件版本不支持：{envelope.get('version')}")
        if envelope.get("encrypted"):
            sealed = str(envelope.get("sealed") or "")
            if not sealed:
                raise ConfigFormatError("加密配置缺少内容")
            payload = unseal(sealed, passphrase)
        else:
            payload = envelope.get("payload")
        if not isinstance(payload, dict):
            raise ConfigFormatError("配置文件缺少 payload")
        return payload

    def preview(self, session: Session, envelope: Dict[str, Any], passphrase: str = "") -> Dict[str, Any]:
        """预览导入会带来哪些变化（不写任何数据）。"""
        payload = self.parse(envelope, passphrase)
        tables = payload.get("tables") or {}
        summary = []
        for name, model, keys in CONFIG_TABLES:
            incoming = len(tables.get(name) or [])
            existing = len(session.execute(select(model)).scalars().all())
            summary.append({"table": name, "incoming": incoming, "existing": existing})
        summary.append({
            "table": "vip_user_models",
            "incoming": len(tables.get("vip_user_models") or []),
            "existing": len(session.execute(select(VipUserModelRow)).scalars().all()),
        })
        return {
            "appVersion": payload.get("appVersion", ""),
            "exportedAt": envelope.get("exportedAt", ""),
            "encrypted": bool(envelope.get("encrypted")),
            "database": {
                "backend": (payload.get("database") or {}).get("backend", ""),
                "urlHint": (payload.get("database") or {}).get("urlHint", ""),
            },
            "settingsCount": len(payload.get("settings") or {}),
            "tables": summary,
            "warnings": self._warnings(payload),
        }

    @staticmethod
    def _warnings(payload: Dict[str, Any]) -> List[str]:
        warnings = []
        settings = payload.get("settings") or {}
        if not settings.get("AUTH_SECRET_KEY"):
            warnings.append("文件不含 AUTH_SECRET_KEY，导入后 VIP / 厂商密钥需重新配置")
        database = payload.get("database") or {}
        # SQLite 本来就没有密码，只有远端库缺密码才需要提示
        if str(database.get("backend") or "sqlite") != "sqlite" and not database.get("password"):
            warnings.append("文件不含数据库密码，切换数据库后需在「数据库连接」补填")
        return warnings

    # ------------------------------------------------------------------ 导入

    def import_config(
        self,
        session: Session,
        envelope: Dict[str, Any],
        passphrase: str = "",
        mode: str = "merge",
    ) -> Dict[str, Any]:
        """把配置写入 ``.env`` 与数据库。

        Args:
            session: 数据库会话（由请求层负责提交）。
            envelope: 配置文件内容。
            passphrase: 加密包口令。
            mode: ``merge`` 只补缺；``replace`` 覆盖同名项（不删文件里没有的行）。

        Returns:
            统计：``{"envKeys": n, "tables": {表: {"inserted": x, "updated": y}}, "restartRequired": True}``。
        """
        payload = self.parse(envelope, passphrase)
        env_updates = self._env_updates(payload)

        tables = payload.get("tables") or {}
        # 导入会改写 .env 里的 AUTH_SECRET_KEY，重启后用的就是文件里的值。
        # 因此厂商密钥必须用"文件里的密钥"加密，否则重启后解不开。
        target_key = str((payload.get("settings") or {}).get("AUTH_SECRET_KEY") or "").strip() \
            or self.settings.auth_secret_key
        stats: Dict[str, Dict[str, int]] = {}
        for name, model, keys in CONFIG_TABLES:
            if name == "model_providers":
                stats[name] = self._import_providers(
                    session, tables.get(name) or [], mode, target_key
                )
                continue
            stats[name] = self._import_rows(session, model, keys, tables.get(name) or [], mode)

        stats["vip_models"] = self._import_models(session, tables.get("vip_models") or [], mode)
        stats["vip_user_models"] = self._import_grants(session, tables.get("vip_user_models") or [], mode)
        session.flush()

        # .env 最后写：数据库写入先成功，避免"配置已切库、数据却没导进去"
        if env_updates:
            write_env(self.env_path, env_updates, order=[k for k, _a, _s in ENV_FIELDS] + list(_DB_ENV_KEYS))

        return {
            "envKeys": len(env_updates),
            "tables": stats,
            "restartRequired": bool(env_updates),
            "warnings": self._warnings(payload),
        }

    def _env_updates(self, payload: Dict[str, Any]) -> Dict[str, str]:
        """把配置包里的设置与数据库参数转成 ``.env`` 键值。"""
        updates: Dict[str, str] = {}
        settings = payload.get("settings") or {}
        for env_key, _attr, _secret in ENV_FIELDS:
            if env_key not in settings:
                continue
            value = settings[env_key]
            text = "" if value is None else str(value)
            # 空串会覆盖掉现有密钥（AUTH_SECRET_KEY 被清空后令牌与密文全废），直接跳过
            if env_key == "AUTH_SECRET_KEY" and not text.strip():
                continue
            updates[env_key] = quote_env(text)

        # 只有文件里真的带了数据库段才改写 DB_*；否则会把本机库配置清成 SQLite
        database = payload.get("database")
        if not isinstance(database, dict) or not database:
            return updates
        backend = str(database.get("backend") or "sqlite").lower()
        if backend in ("sqlite", "mysql", "postgresql"):
            updates["DB_BACKEND"] = quote_env(backend)
            updates["DB_HOST"] = quote_env(str(database.get("host") or ""))
            updates["DB_PORT"] = quote_env(str(database.get("port") or ""))
            updates["DB_NAME"] = quote_env(str(database.get("name") or ""))
            updates["DB_USER"] = quote_env(str(database.get("user") or ""))
            updates["DB_PASSWORD"] = quote_env(str(database.get("password") or ""))
            # SQLite 必须显式指定文件位置，否则会落到目标机的默认相对路径
            sqlite_path = str(database.get("sqlitePath") or "")
            from app.util.db_url import build_database_url

            updates["DATABASE_URL"] = quote_env(
                build_database_url("sqlite", sqlite_path=sqlite_path) if backend == "sqlite" else ""
            )
        return updates

    def _import_rows(
        self,
        session: Session,
        model,
        keys: Tuple[str, ...],
        rows: Sequence[Dict[str, Any]],
        mode: str,
    ) -> Dict[str, int]:
        """按业务主键 upsert；``merge`` 下已存在的行不动。"""
        inserted = updated = skipped = 0
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            filters = []
            valid = True
            for key in keys:
                value = raw.get(key)
                if value is None or str(value) == "":
                    valid = False
                    break
                filters.append(getattr(model, key) == value)
            if not valid:
                skipped += 1
                continue

            existing = session.execute(select(model).where(*filters)).scalars().first()
            if existing is not None:
                if mode != "replace":
                    skipped += 1
                    continue
                for col in model.__table__.columns:
                    if col.name == "id" or col.name in keys:
                        continue
                    if col.name in raw:
                        setattr(existing, col.name, _dejsonify(col, raw[col.name]))
                updated += 1
                continue

            values = {}
            for col in model.__table__.columns:
                if col.name == "id" and col.primary_key:
                    continue  # 让目标库自己分配，避免与现有 id 冲突
                if col.name in raw:
                    values[col.name] = _dejsonify(col, raw[col.name])
            session.add(model(**values))
            inserted += 1
        return {"inserted": inserted, "updated": updated, "skipped": skipped}

    def _import_providers(
        self, session: Session, rows: Sequence[Dict[str, Any]], mode: str, secret_key: str = ""
    ) -> Dict[str, int]:
        """导入厂商配置；``secret_key`` 为导入后生效的 AUTH_SECRET_KEY。"""
        key_material = secret_key or self.settings.auth_secret_key
        inserted = updated = skipped = 0
        for raw in rows:
            vendor = str(raw.get("vendor") or "").strip()
            name = str(raw.get("name") or "").strip()
            if not vendor or not name:
                skipped += 1
                continue
            existing = session.execute(
                select(AiProviderRow).where(AiProviderRow.vendor == vendor, AiProviderRow.name == name)
            ).scalars().first()
            api_key = str(raw.get("apiKey") or "")
            if existing is None:
                session.add(AiProviderRow(
                    vendor=vendor,
                    name=name,
                    base_url=str(raw.get("base_url") or ""),
                    api_key_enc=encrypt_secret(api_key, key_material),
                    api_key_hint=mask_secret(api_key),
                    enabled=bool(raw.get("enabled", True)),
                    is_local=bool(raw.get("is_local", False)),
                    timeout_seconds=int(raw.get("timeout_seconds") or 60),
                    extra_json=str(raw.get("extra_json") or "{}"),
                    created_at=utcnow(),
                    updated_at=utcnow(),
                ))
                inserted += 1
                continue
            if mode != "replace":
                skipped += 1
                continue
            existing.base_url = str(raw.get("base_url") or existing.base_url)
            existing.enabled = bool(raw.get("enabled", existing.enabled))
            existing.is_local = bool(raw.get("is_local", existing.is_local))
            existing.timeout_seconds = int(raw.get("timeout_seconds") or existing.timeout_seconds)
            existing.extra_json = str(raw.get("extra_json") or existing.extra_json)
            if api_key:
                existing.api_key_enc = encrypt_secret(api_key, key_material)
                existing.api_key_hint = mask_secret(api_key)
            existing.updated_at = utcnow()
            updated += 1
        return {"inserted": inserted, "updated": updated, "skipped": skipped}

    def _import_models(self, session: Session, rows: Sequence[Dict[str, Any]], mode: str) -> Dict[str, int]:
        provider_ids = {
            (row.vendor, row.name): row.id
            for row in session.execute(select(AiProviderRow)).scalars().all()
        }
        inserted = updated = skipped = 0
        for raw in rows:
            model_key = str(raw.get("model_key") or "").strip()
            if not model_key:
                skipped += 1
                continue
            provider_id = provider_ids.get(
                (str(raw.get("providerVendor") or ""), str(raw.get("providerName") or "")), 0
            )
            existing = session.get(VipModelRow, model_key)
            if existing is None:
                session.add(VipModelRow(
                    model_key=model_key,
                    name=str(raw.get("name") or model_key),
                    provider=str(raw.get("provider") or "openai-compatible"),
                    provider_id=provider_id,
                    upstream_model=str(raw.get("upstream_model") or model_key),
                    context_window=int(raw.get("context_window") or 131072),
                    reasoning=str(raw.get("reasoning") or "off"),
                    temperature=str(raw.get("temperature") or ""),
                    max_tokens=int(raw.get("max_tokens") or 0),
                    is_default=bool(raw.get("is_default", False)),
                    enabled=bool(raw.get("enabled", True)),
                    sort_order=int(raw.get("sort_order") or 100),
                    updated_at=utcnow(),
                ))
                inserted += 1
                continue
            if mode != "replace":
                skipped += 1
                continue
            for col in VipModelRow.__table__.columns:
                if col.name in ("model_key", "updated_at"):
                    continue
                if col.name == "provider_id":
                    existing.provider_id = provider_id
                elif col.name in raw:
                    setattr(existing, col.name, _dejsonify(col, raw[col.name]))
            existing.updated_at = utcnow()
            updated += 1
        return {"inserted": inserted, "updated": updated, "skipped": skipped}

    def _import_grants(self, session: Session, rows: Sequence[Dict[str, Any]], mode: str) -> Dict[str, int]:
        users = {row.username: row.id for row in session.execute(select(VipUserRow)).scalars().all()}
        models = {row.model_key for row in session.execute(select(VipModelRow)).scalars().all()}
        inserted = skipped = 0
        for raw in rows:
            username = str(raw.get("username") or "")
            model_key = str(raw.get("modelKey") or "")
            uid = users.get(username)
            if uid is None or model_key not in models:
                skipped += 1
                continue
            existing = session.get(VipUserModelRow, (uid, model_key))
            if existing is not None:
                skipped += 1
                continue
            session.add(VipUserModelRow(vip_user_id=uid, model_key=model_key, granted_at=utcnow()))
            inserted += 1
        return {"inserted": inserted, "updated": 0, "skipped": skipped}


#: 数据库参数的 ``.env`` 键（导入时按顺序追加）
_DB_ENV_KEYS = ("DB_BACKEND", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "DATABASE_URL")


def dump_table(session: Session, model, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """把整张表导成 JSON 行（备份包用）。"""
    stmt = select(model)
    if limit:
        stmt = stmt.limit(limit)
    return [
        {col.name: _jsonify(getattr(row, col.name)) for col in model.__table__.columns}
        for row in session.execute(stmt).scalars().all()
    ]


def table_names() -> List[str]:
    """全部 ORM 表名（含新增的备份表）。"""
    return [t.name for t in Base.metadata.sorted_tables]


def read_env_keys(path: Path) -> Dict[str, str]:
    """读取 ``.env``（配置导出用于对比差异时使用）。"""
    return read_env(path)
