-- ---------------------------------------------------------------------------
-- 019_market_permission
--
-- 「大盘数据」模块是 2026-11-27 新增的，但当时只加了前端入口：
--   · 模块访问权限（role_module_permissions）里没有 market，关不掉；
--   · 功能启停（feature_flags）里也没有 market，接口没有 403 兜底。
--
-- 这里补上功能开关；模块权限不需要预置行 —— 未配置即默认允许，
-- 管理员在后台勾选后会写入显式记录。
-- ---------------------------------------------------------------------------

INSERT OR IGNORE INTO feature_flags (feature_key, name, enabled, updated_at) VALUES
    ('market', '大盘数据', 1, CURRENT_TIMESTAMP);
