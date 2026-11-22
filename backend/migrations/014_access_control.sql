-- ---------------------------------------------------------------------------
-- 014_access_control
--
-- AI 分析分支：管理员登录、角色模块权限、功能启停。
-- 普通用户默认只读 data_display 等现有展示模块；设置与 AI 应用只属于 ADMIN。
-- 管理员账号由 AuthService 在启动时按 .env 配置幂等创建（密码需要 PBKDF2 哈希，
-- 不能在 SQL 迁移里写死明文）。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'USER',   -- ADMIN / USER
    display_name  TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1,
    created_at    DATETIME NOT NULL,
    updated_at    DATETIME NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_users_username ON users (username);

CREATE TABLE IF NOT EXISTS role_module_permissions (
    role        TEXT NOT NULL,                    -- ADMIN / USER
    module_key  TEXT NOT NULL,
    allowed     INTEGER NOT NULL DEFAULT 1,
    updated_at  DATETIME NOT NULL,
    PRIMARY KEY (role, module_key)
);

CREATE TABLE IF NOT EXISTS feature_flags (
    feature_key TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    updated_at  DATETIME NOT NULL
);

INSERT OR IGNORE INTO feature_flags (feature_key, name, enabled, updated_at) VALUES
    ('data_display', '现有数据展示页面', 1, CURRENT_TIMESTAMP),
    ('finance',      '财报数据', 1, CURRENT_TIMESTAMP),
    ('dividend',     '股息率 / 利差', 1, CURRENT_TIMESTAMP),
    ('peer_compare', '同业对比', 1, CURRENT_TIMESTAMP),
    ('dca',          '模拟定投', 1, CURRENT_TIMESTAMP),
    ('fund_compare', '基金对比', 1, CURRENT_TIMESTAMP);
