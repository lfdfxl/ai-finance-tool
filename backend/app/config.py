"""应用配置。

用途: 集中读取环境变量，向各层提供不可变配置对象。
模块: config
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: pydantic-settings

安全约定:
    - 密钥类配置（GF_SKILLS_APIKEY）只存在于服务端进程环境，不写死、不入库、不下发前端。
    - repr/日志中该字段被脱敏为 ``***``。
"""

from __future__ import annotations

from functools import lru_cache
import logging
from pathlib import Path
from typing import List

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.util.db_url import build_database_url, detect_kind, mask_url

# 后端包根目录（.../backend）
BACKEND_ROOT = Path(__file__).resolve().parent.parent
# 仓库根目录（.../ai-finance-tool）
PROJECT_ROOT = BACKEND_ROOT.parent


#: 仓库已公开，这些密钥值等于明文：命中即拒绝启动
WEAK_SECRET_KEYS = frozenset({"dev-only-change-me", "change-me", "changeme", "secret"})
#: 密钥最小长度（deploy.sh 用 secrets.token_hex(32) 生成 64 位）
MIN_SECRET_KEY_LEN = 32

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """全局配置。

    所有字段均可通过同名大写环境变量覆盖，例如 ``DATABASE_URL``。

    Attributes:
        database_url: SQLAlchemy 连接串，默认落在 ``backend/data/affin.db``。
        data_provider_chain: 数据源优先级列表，按顺序回退。
        gf_skills_apikey: 广发证券 GF Skills 接口密钥，可为空。
        search_history_limit: 匿名搜索历史去重后保留条数。
        http_timeout_seconds: 单次外部请求超时。
        http_max_retries: 外部请求最大重试次数。
        log_level: 日志级别。
        allow_sample_data: 是否允许回退到示例数据。
        cors_allow_origins: CORS 白名单。
    """

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(default="sqlite:///./data/affin.db")
    # 数据库连接管理：默认 SQLite；管理员可切到 MySQL / PostgreSQL。
    # 这里只放连接参数，密码同样只存在服务端 .env，不入库、不下发前端。
    db_backend: str = Field(default="sqlite")
    db_host: str = Field(default="")
    db_port: int = Field(default=0)
    db_name: str = Field(default="")
    db_user: str = Field(default="")
    db_password: SecretStr = Field(default=SecretStr(""))
    data_provider_chain: str = Field(default="eastmoney,sample")
    gf_skills_apikey: SecretStr = Field(default=SecretStr(""))
    search_history_limit: int = Field(default=24, ge=1, le=200)
    http_timeout_seconds: float = Field(default=12.0, gt=0, le=60)
    http_max_retries: int = Field(default=2, ge=0, le=5)
    log_level: str = Field(default="INFO")
    allow_sample_data: bool = Field(default=True)
    cors_allow_origins: str = Field(default="*")
    # AI 分析分支：管理员登录与权限控制。部署时务必用 .env 覆盖下面三个默认值。
    auth_secret_key: str = Field(default="dev-only-change-me")
    admin_username: str = Field(default="admin")
    admin_initial_password: str = Field(default="Admin@123456")
    # 本地开发/测试可显式放行弱密钥；生产不要开。
    allow_insecure_secret: bool = Field(default=False)
    # 首次运行是否自动建管理员。默认 False：改为打开管理页由管理员自己设置账号密码
    # （setup 引导页），避免部署脚本生成的随机密码没人知道。
    # 无人值守部署（CI/容器）可设 AUTO_CREATE_ADMIN=true 保留旧的自动创建行为。
    auto_create_admin: bool = Field(default=False)
    # 双端口隔离：public=8848 普通用户只读页，admin=8849 管理页。
    # 由启动脚本按实例注入 ACCESS_MODE；应用据此拦截管理接口、选择首页。
    access_mode: str = Field(default="public")
    # VIP 用户组：默认配额（-1 表示不限）。管理员可在管理后台逐个调整。
    vip_default_quota_total: int = Field(default=200, ge=-1, le=1_000_000)
    vip_default_quota_daily: int = Field(default=50, ge=-1, le=100_000)
    # AI 上游：具体厂商（地址、密钥、模型）在管理后台「模型配置」里维护并加密入库，
    # 这里只留一个默认超时，供新建厂商配置时预填。密钥永不进环境变量导出到前端。
    ai_upstream_timeout_seconds: float = Field(default=60.0, gt=0, le=300)

    @field_validator("access_mode")
    @classmethod
    def _check_mode(cls, v: str) -> str:
        """只允许 public / admin 两种运行模式。"""
        mode = v.strip().lower()
        if mode not in ("public", "admin"):
            raise ValueError(f"ACCESS_MODE 只能是 public 或 admin，收到 {v!r}")
        return mode

    @field_validator("log_level")
    @classmethod
    def _check_level(cls, v: str) -> str:
        """校验并归一化日志级别。"""
        level = v.strip().upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if level not in allowed:
            raise ValueError(f"LOG_LEVEL 必须是 {sorted(allowed)} 之一，收到 {v!r}")
        return level

    @field_validator("db_backend")
    @classmethod
    def _check_db_backend(cls, v: str) -> str:
        """只允许 sqlite / mysql / postgresql 三种后端。"""
        backend = v.strip().lower()
        if backend not in ("sqlite", "mysql", "postgresql"):
            raise ValueError(f"DB_BACKEND 只能是 sqlite / mysql / postgresql，收到 {v!r}")
        return backend

    @model_validator(mode="before")
    @classmethod
    def _drop_blank_values(cls, values: object) -> object:
        """把空字符串当作「未配置」，交给字段默认值兜底。

        ``.env.example`` 里 ``DB_HOST=`` / ``DB_PORT=`` 这类键是留空的，照 README
        复制成 ``.env`` 后空串会直接送进 int 字段，pydantic 抛 ValidationError，
        进程起不来。留空的语义本来就是「用默认值」，因此在入口处丢掉空串键。

        但「被丢掉」这件事不能静默：``AUTH_SECRET_KEY=`` 留空会落到公开仓库里的
        弱值上（由 :meth:`check_auth_secret` 拒绝启动），其它字段被换回默认值也
        需要留下痕迹，否则运维改了半天 .env 却不知道改动没生效。
        """
        if not isinstance(values, dict):
            return values
        dropped = [
            key
            for key, value in values.items()
            if isinstance(value, str) and value.strip() == ""
        ]
        if dropped:
            logger.warning(
                "配置项 %s 在 .env 里是空值，按「未配置」处理并回落到默认值",
                ", ".join(sorted(dropped)),
            )
        return {key: value for key, value in values.items() if key not in dropped}

    @model_validator(mode="after")
    def _compose_database_url(self) -> "Settings":
        """MySQL / PostgreSQL 时用连接参数拼出 ``database_url``。

        密码与用户名做 URL 编码，避免 ``@ : / #`` 等字符破坏连接串。
        SQLite 保持原样（仍可由 DATABASE_URL 直接指定文件路径）。
        """
        if self.db_backend == "sqlite":
            return self
        # 统一走 util.db_url 的构造逻辑（含 URL 编码规则），避免两处实现漂移
        self.database_url = build_database_url(
            self.db_backend,
            host=self.db_host,
            port=self.db_port,
            name=self.db_name,
            user=self.db_user,
            password=self.db_password.get_secret_value(),
        )
        return self

    @property
    def db_kind(self) -> str:
        """当前实际数据库类型（兼容只配 DATABASE_URL 的老部署）。"""
        return detect_kind(self.database_url)

    @property
    def masked_database_url(self) -> str:
        """脱敏后的连接串，用于日志与接口回显（隐藏密码）。"""
        return mask_url(self.database_url)

    @property
    def provider_chain(self) -> List[str]:
        """解析后的数据源优先级列表（小写、去空）。"""
        return [p.strip().lower() for p in self.data_provider_chain.split(",") if p.strip()]

    @property
    def cors_origins(self) -> List[str]:
        """解析后的 CORS 白名单。"""
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]

    @property
    def sqlite_path(self) -> Path | None:
        """当使用 SQLite 时返回绝对文件路径，否则返回 None。"""
        prefix = "sqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix):]
        p = Path(raw)
        if not p.is_absolute():
            p = (BACKEND_ROOT / raw).resolve()
        return p

    def ensure_sqlite_dir(self) -> None:
        """确保 SQLite 文件所在目录存在。"""
        path = self.sqlite_path
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def check_auth_secret(self) -> None:
        """启动守卫：拒绝公开仓库里已知的弱密钥与默认口令。

        仓库公开后 ``dev-only-change-me`` 与 ``Admin@123456`` 等于明文。这个密钥
        同时用于签发管理员令牌与加密已存的 AI 厂商密钥、备份远端密码，弱密钥等于
        任何人可伪造管理员令牌、解开库里的密文。``_drop_blank_values`` 又会把留空
        静默换成默认值，因此必须在启动时拦下，而不是等运行时。

        Raises:
            RuntimeError: 密钥命中弱值/过短，或自动建管理员时仍用默认口令。
        """
        if self.allow_insecure_secret:
            return
        key = self.auth_secret_key.strip()
        if key.lower() in WEAK_SECRET_KEYS or len(key) < MIN_SECRET_KEY_LEN:
            raise RuntimeError(
                "AUTH_SECRET_KEY 不可用：命中公开仓库里的弱值或长度不足 "
                f"{MIN_SECRET_KEY_LEN} 位。请在 backend/.env 里设置随机值："
                "openssl rand -hex 32（仅本地开发可设 ALLOW_INSECURE_SECRET=true 放行）"
            )
        if self.auto_create_admin and self.admin_initial_password == "Admin@123456":
            raise RuntimeError(
                "AUTO_CREATE_ADMIN=true 时不能沿用默认口令 Admin@123456（已随仓库公开）。"
                "请在 backend/.env 里设置 ADMIN_INITIAL_PASSWORD，"
                "或去掉 AUTO_CREATE_ADMIN 改走 8849 的初始化引导"
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回进程级单例配置。

    Returns:
        Settings: 已加载的环境配置。

    Example:
        >>> get_settings().search_history_limit
        20
    """
    return Settings()
