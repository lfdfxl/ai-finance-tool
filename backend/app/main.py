"""FastAPI 应用入口。

用途: 组装应用（中间件、异常处理、路由、静态资源），并暴露 ASGI app 对象。
模块: main
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: fastapi, app.*

启动:
    uvicorn app.main:app --host 127.0.0.1 --port 8000
或:
    python -m app.main
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import PROJECT_ROOT, get_settings
from app.controller import access as access_controller
from app.controller import access_public as access_public_controller
from app.controller import ai_admin as ai_admin_controller
from app.controller import backup_admin as backup_admin_controller
from app.controller import db_admin as db_admin_controller
from app.controller import funds as funds_controller
from app.controller import history as history_controller
from app.controller import market as market_controller
from app.controller import sector as sector_controller
from app.controller import service_control as service_control_controller
from app.controller import setup_admin as setup_admin_controller
from app.controller import stocks as stocks_controller
from app.controller import vip_admin as vip_admin_controller
from app.controller import vip_public as vip_public_controller
from app.deps import Container
from app.errors import ErrorCode, register_exception_handlers
from app.logging_conf import RequestIdMiddleware, setup_logging
from app.service.backup_scheduler import BackupScheduler
from migrations.migrate import run_migrations

logger = logging.getLogger(__name__)

FRONTEND_DIR = PROJECT_ROOT / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """应用生命周期：启动时迁移建表与装载容器，关闭时释放资源。

    Args:
        app: FastAPI 实例。

    Yields:
        None
    """
    settings = get_settings()
    # 启动守卫：弱密钥 / 默认口令在公开仓库里等于明文，必须在迁移建表之前拦下
    settings.check_auth_secret()
    setup_logging(settings.log_level)
    # 连接串含密码（明文或 URL 编码都能还原），日志只输出脱敏版本
    logger.info("服务启动中 DATABASE_URL=%s", settings.masked_database_url)

    # 建表（幂等）：确保服务可独立启动，不依赖外部手工准备
    applied = run_migrations()
    logger.info("数据库迁移完成 applied=%d", applied)

    app.state.container = Container(settings)
    # 初始管理员：
    #   默认不自动创建 —— 首次打开管理页会进入「初始化」引导，由管理员自己设置账号密码；
    #   AUTO_CREATE_ADMIN=true 时保留旧行为（用 .env 的 ADMIN_INITIAL_PASSWORD 建号），
    #   供不方便开浏览器的无人值守部署使用。
    if settings.auto_create_admin:
        with app.state.container.db.session() as session:
            app.state.container.access_service.ensure_bootstrap_admin(session)
        logger.info("已按 AUTO_CREATE_ADMIN=true 初始化管理员 %s", settings.admin_username)
    else:
        logger.info("未自动创建管理员：首次打开 8849 将进入初始化引导")

    # 自动备份只在管理端口跑：两个进程都跑会重复备份、互相覆盖记录
    scheduler = None
    if settings.access_mode == "admin":
        scheduler = BackupScheduler(app.state.container.backup_service)
        await scheduler.start()
        app.state.backup_scheduler = scheduler
    logger.info(
        "数据源链=%s 历史保留=%d",
        [p.name for p in app.state.container.registry.providers()],
        settings.search_history_limit,
    )
    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler.stop()
        logger.info("服务关闭，释放资源")
        app.state.container.close()


def create_app() -> FastAPI:
    """构造并配置 FastAPI 应用。

    Returns:
        FastAPI 实例。

    Example:
        >>> app = create_app()  # doctest: +SKIP
    """
    settings = get_settings()

    # 双端口隔离：access_mode 决定本进程提供哪一套页面/接口。
    # public（8848）= 普通用户只读；admin（8849）= 管理登录页与管理接口。
    # 存入 app.state，供 deps.is_admin_mode / 中间件读取。
    access_mode = settings.access_mode

    app = FastAPI(
        title="AI金融数据工具 API",
        version="0.1.0",
        description=(
            "本期范围：股票模块 —— 股价 / PE / PB 绘图。\n\n"
            "**免责声明**：数据仅供参考，不构成投资建议。行情可能延迟。\n\n"
            "所有接口统一返回 `{code, message, data, requestId}`。"
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    # 中间件顺序：requestId 必须在最外层，保证异常处理器也能拿到 rid
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,      # 令牌走 Authorization 头，非 Cookie
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-Id", "Authorization"],
        expose_headers=["X-Request-Id"],
    )

    register_exception_handlers(app)

    # 供依赖注入读取：本进程运行在哪个端口角色
    app.state.access_mode = access_mode

    # 只读的当前配置两种模式都挂载（普通页据此隐藏被关掉的菜单）。
    app.include_router(access_public_controller.router)

    # VIP 自助接口也两种模式都挂载：VIP 用户是在 8848 普通页上使用 AI 应用的。
    # 该组只认 typ=vip 的令牌，且只读写自己的数据，不提供任何管理动作。
    app.include_router(vip_public_controller.router)

    # 管理接口整组只挂载到管理端口；普通端口 8848 上这些路径根本不存在（404），
    # 从路由层面杜绝越权，而不是仅靠前端隐藏或令牌判断。
    if access_mode == "admin":
        app.include_router(setup_admin_controller.router)
        app.include_router(access_controller.router)
        app.include_router(vip_admin_controller.router)
        app.include_router(ai_admin_controller.router)
        app.include_router(db_admin_controller.router)
        app.include_router(backup_admin_controller.router)
        app.include_router(service_control_controller.router)

    app.include_router(stocks_controller.router)
    app.include_router(history_controller.router)
    app.include_router(funds_controller.router)
    # 大盘数据是公开只读行情，两个端口都挂
    app.include_router(market_controller.router)
    app.include_router(sector_controller.router)

    _mount_frontend(app, access_mode)

    return app


class NoCacheStaticFiles(StaticFiles):
    """带 ``Cache-Control: no-cache`` 的静态文件服务。

    为什么必须这么做（2026-10-30 实测）:
        本地工具的前端会频繁改动，而 Starlette 的 StaticFiles 默认只发
        ``ETag`` / ``Last-Modified``、**不发 Cache-Control**，浏览器于是按
        「启发式新鲜度」（约 mtime 之后 10% 的时间）直接复用缓存、不来校验。
        结果改了 ``assets/peer.js`` 之后，页面上的旧 ES module 仍然生效 ——
        服务端 curl 拿到的已是新内容，用户看到的却还是旧界面，极易误判成
        「功能没做」。

    ``no-cache`` 不是「不缓存」，而是「每次使用前必须回源校验」：
    文件没变时服务端仍返回 304，开销可忽略；文件一变立刻生效。
    """

    async def get_response(self, path: str, scope):  # type: ignore[no-untyped-def]
        """在父类响应上补一个 Cache-Control 头。"""
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _mount_frontend(app: FastAPI, access_mode: str = "public") -> None:
    """挂载前端静态资源与首页。

    首页按运行模式区分：public 端口返回普通用户展示页 index.html；
    admin 端口返回独立的管理登录页 admin.html。两端口共用 assets/vendor。

    Args:
        app: FastAPI 实例。
        access_mode: 运行模式 public / admin。
    """
    if not FRONTEND_DIR.exists():
        logger.warning("未找到前端目录，跳过静态资源挂载 path=%s", FRONTEND_DIR)
        return

    entry = "admin.html" if access_mode == "admin" else "index.html"
    entry_path = FRONTEND_DIR / entry
    if not entry_path.exists():
        logger.warning("首页文件不存在 path=%s，回退 index.html", entry_path)
        entry_path = FRONTEND_DIR / "index.html"

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """返回当前模式对应的单页入口。"""
        return FileResponse(entry_path)

    assets = FRONTEND_DIR / "assets"
    if assets.exists():
        app.mount("/assets", NoCacheStaticFiles(directory=str(assets)), name="assets")

    vendor = FRONTEND_DIR / "vendor"
    if vendor.exists():
        app.mount("/vendor", NoCacheStaticFiles(directory=str(vendor)), name="vendor")


app = create_app()


def main() -> None:
    """本地开发入口。"""
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
