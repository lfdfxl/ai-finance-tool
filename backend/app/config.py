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
from pathlib import Path
from typing import List

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 后端包根目录（.../backend）
BACKEND_ROOT = Path(__file__).resolve().parent.parent
# 仓库根目录（.../ai-finance-tool）
PROJECT_ROOT = BACKEND_ROOT.parent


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
