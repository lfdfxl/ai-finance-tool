"""配置备份 / 自动备份 DTO（仅管理端口使用）。"""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field

#: 支持的备份目标协议
TargetType = Literal["local", "ftp", "sftp", "tftp", "smb"]
#: 备份周期
Frequency = Literal["daily", "weekly", "monthly"]


class BackupSettingsRequest(BaseModel):
    """管理员提交的自动备份配置。

    远程密码留空表示沿用已保存的密码（界面不回显）。
    """

    enabled: bool = False
    frequency: Frequency = "daily"
    timeOfDay: str = Field(default="02:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    weekday: int = Field(default=1, ge=1, le=7, description="每周触发日，1=周一")
    dayOfMonth: int = Field(default=1, ge=1, le=28, description="每月触发日")
    retention: int = Field(default=7, ge=1, le=365, description="本地保留份数")
    targetType: TargetType = "local"
    localDir: str = Field(default="./backups", max_length=255)
    remoteHost: str = Field(default="", max_length=255)
    remotePort: int = Field(default=0, ge=0, le=65535)
    remoteUser: str = Field(default="", max_length=128)
    remotePassword: str = Field(default="", max_length=512)
    remotePath: str = Field(default="", max_length=255)
    remoteSecure: bool = Field(default=False, description="FTP 走 FTPS；SMB 走加密协商")
    includeConfig: bool = True
    includeDb: bool = True
    dbScope: Literal["config", "all"] = "config"


class BackupTestRequest(BackupSettingsRequest):
    """测试目标连通性；其余字段（周期等）忽略。"""


class ConfigExportRequest(BaseModel):
    """导出应用配置。"""

    passphrase: str = Field(default="", max_length=128, description="留空则明文导出")
    includeSecrets: bool = Field(
        default=True, description="是否包含 API Key / 密码；关闭后导入需手工补"
    )


class ConfigImportRequest(BaseModel):
    """导入应用配置。"""

    config: Dict[str, Any] = Field(..., description="导出文件解析后的 JSON")
    passphrase: str = Field(default="", max_length=128)
    mode: Literal["merge", "replace"] = Field(
        default="merge", description="merge=保留现有并补缺；replace=覆盖同名项"
    )


class RestoreRequest(BaseModel):
    """从备份包恢复数据库。"""

    fileName: str = Field(default="", max_length=255)
    contentBase64: str = Field(..., description="备份 zip 的 base64 内容")
    confirm: str = Field(default="", description="必须等于 RESTORE 才执行")
    scope: Literal["config", "all"] = Field(default="config")


class BackupSettingsView(BaseModel):
    """自动备份配置的出参（密码脱敏）。"""

    enabled: bool
    frequency: str
    timeOfDay: str
    weekday: int
    dayOfMonth: int
    retention: int
    targetType: str
    localDir: str
    remoteHost: str
    remotePort: int
    remoteUser: str
    remotePath: str
    remoteSecure: bool
    hasPassword: bool
    includeConfig: bool
    includeDb: bool
    dbScope: str
    updatedAt: Optional[str] = None
    lastRunAt: Optional[str] = None
    lastStatus: str = ""
    lastMessage: str = ""
    nextRunAt: Optional[str] = None
    backupDir: str = ""
