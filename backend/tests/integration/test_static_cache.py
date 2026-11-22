"""静态资源缓存策略测试。

用途: 锁定「前端静态资源必须带 Cache-Control: no-cache」这条约定。
模块: tests.integration.test_static_cache
作者: WorkBuddy
创建/更新时间: 2026-10-30
依赖: pytest

背景（真实事故，2026-10-30）:
    Starlette 的 StaticFiles 默认只发 ETag / Last-Modified、**不发 Cache-Control**，
    浏览器于是按启发式新鲜度直接复用缓存、不来校验。改了 assets/peer.js 之后
    用户页面里的旧 ES module 仍然生效 —— 服务端 curl 已是新内容、界面却还是旧的，
    表现为「功能没做」，排查成本很高。
"""

from __future__ import annotations

import pytest

#: 需要强制回源校验的静态资源路径
STATIC_PATHS = [
    "/assets/app.css",
    "/assets/app.js",
    "/assets/peer.js",
    "/assets/peer/table.js",
    "/assets/peer/charts.js",
    "/vendor/echarts.min.js",
]


class TestStaticCacheControl:
    """静态资源必须 no-cache（可缓存但每次用前校验）。"""

    @pytest.mark.parametrize("path", STATIC_PATHS)
    def test_static_assets_are_revalidated(self, client, path: str) -> None:
        """每个静态文件都应返回 200 且带 Cache-Control: no-cache。"""
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert resp.headers.get("cache-control") == "no-cache", path

    def test_api_responses_are_not_marked_no_cache(self, client) -> None:
        """接口不走这条规则：不应被误加 no-cache（避免误伤后续可能的缓存设计）。"""
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") is None

    def test_index_html_served(self, client_factory) -> None:
        """普通端口(public)首页返回 index.html，引用的静态资源路径未变。"""
        with client_factory([], ACCESS_MODE="public") as c:
            resp = c.get("/")
            assert resp.status_code == 200
            body = resp.text
            assert '/assets/app.js' in body
            assert '/vendor/echarts.min.js' in body
            assert 'adminLoginBtn' not in body

    def test_admin_html_served_on_admin_mode(self, client_factory) -> None:
        """管理端口(admin)首页返回独立管理页 admin.html。"""
        with client_factory([], ACCESS_MODE="admin") as c:
            resp = c.get("/")
            assert resp.status_code == 200
            assert '管理后台' in resp.text
            assert '/assets/admin.js' in resp.text
