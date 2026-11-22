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
from app.controller import funds as funds_controller
from app.controller import history as history_controller
from app.controller import stocks as stocks_controller
from app.deps import Container
from app.errors import ErrorCode, register_exception_handlers
from app.logging_conf import RequestIdMiddleware, setup_logging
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
    setup_logging(settings.log_level)
    logger.info("服务启动中 DATABASE_URL=%s", settings.database_url)

    # 建表（幂等）：确保服务可独立启动，不依赖外部手工准备
    applied = run_migrations()
    logger.info("数据库迁移完成 applied=%d", applied)

    app.state.container = Container(settings)
    # 初始管理员：密码来自 .env，幂等创建；普通用户不需要登录即可看展示页
    with app.state.container.db.session() as session:
        app.state.container.access_service.ensure_bootstrap_admin(session)
    logger.info(
        "数据源链=%s 历史保留=%d",
        [p.name for p in app.state.container.registry.providers()],
        settings.search_history_limit,
    )
    try:
        yield
    finally:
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
        allow_credentials=False,      # 不做登录，无需携带凭证
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Request-Id", "Authorization"],
        expose_headers=["X-Request-Id"],
    )

    register_exception_handlers(app)

    app.include_router(access_controller.router)
    app.include_router(stocks_controller.router)
    app.include_router(history_controller.router)
    app.include_router(funds_controller.router)

    _mount_frontend(app)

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


def _mount_frontend(app: FastAPI) -> None:
    """挂载前端静态资源与首页。

    Args:
        app: FastAPI 实例。
    """
    if not FRONTEND_DIR.exists():
        logger.warning("未找到前端目录，跳过静态资源挂载 path=%s", FRONTEND_DIR)
        return

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        """返回单页应用入口。"""
        return FileResponse(FRONTEND_DIR / "index.html")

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
