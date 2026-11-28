"""首次运行初始化 DTO（管理端口专用）。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SetupRequest(BaseModel):
    """管理员在引导页填写的信息。"""

    # 长度/强度由 SetupService 校验：放在 DTO 里会被 FastAPI 拦成 422，
    # 前端只能拿到"请求参数不合法"，说不出到底哪一项不对。
    username: str = Field(..., max_length=32, description="管理员账号")
    password: str = Field(..., max_length=128, description="登录密码")
    confirmPassword: str = Field(default="", max_length=128, description="确认密码")
    displayName: str = Field(default="", max_length=32, description="显示名，可空")


class SetupStatus(BaseModel):
    """初始化状态：前端据此决定显示引导页还是登录页。"""

    initialized: bool
    userCount: int
    defaultUsername: str
