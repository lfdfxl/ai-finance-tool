-- ---------------------------------------------------------------------------
-- 015_vip_ai
--
-- VIP 用户组与 AI 调用配额（AI 分析分支）。
--
-- 隔离原则（用户明确要求，也是防注入的最后一道墙）：
--   1. VIP 账号单独一张 vip_users 表，与管理员/一般用户的 users 表**物理分离**；
--      登录令牌带 typ=vip，校验时按 typ 决定查哪张表，不存在"同一条 SQL 里
--      对两张表做 OR 判断"的写法，因此注入也拿不到跨表数据。
--   2. 所有访问一律走 SQLAlchemy 参数化绑定，仓库层不拼接任何用户输入；
--      账号名额外用白名单正则约束，模型 key 也必须在 vip_models 白名单内。
--   3. 管理员接口只挂载在 8849 管理端口；8848 端口只有 VIP 自助接口，
--      且该接口只认 typ=vip 的令牌，管理员令牌在此无效。
--
-- 配额口径：
--   quota_total = 累计可用次数（-1 表示不限）
--   quota_daily = 每日可用次数（-1 表示不限），按 vip_ai_calls 当天成功条数计
--   quota_used  = 累计已用次数（成功调用才 +1；上游异常会回退，不白扣次数）
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS vip_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    display_name  TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 1,
    quota_total   INTEGER NOT NULL DEFAULT 200,
    quota_daily   INTEGER NOT NULL DEFAULT 50,
    quota_used    INTEGER NOT NULL DEFAULT 0,
    note          TEXT NOT NULL DEFAULT '',
    created_at    DATETIME NOT NULL,
    updated_at    DATETIME NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_vip_users_username ON vip_users (username);

CREATE TABLE IF NOT EXISTS vip_models (
    model_key  TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    provider   TEXT NOT NULL DEFAULT 'openai-compatible',
    enabled    INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    updated_at DATETIME NOT NULL
);

INSERT OR IGNORE INTO vip_models (model_key, name, provider, enabled, sort_order, updated_at) VALUES
    ('deepseek-chat', 'DeepSeek 对话模型', 'openai-compatible', 1, 10, CURRENT_TIMESTAMP),
    ('qwen-plus',     '通义千问 Plus',   'openai-compatible', 1, 20, CURRENT_TIMESTAMP),
    ('glm-4-flash',   '智谱 GLM-4-Flash', 'openai-compatible', 1, 30, CURRENT_TIMESTAMP);

CREATE TABLE IF NOT EXISTS vip_user_models (
    vip_user_id INTEGER NOT NULL,
    model_key   TEXT NOT NULL,
    granted_at  DATETIME NOT NULL,
    PRIMARY KEY (vip_user_id, model_key)
);
CREATE INDEX IF NOT EXISTS ix_vip_user_models_user ON vip_user_models (vip_user_id);

CREATE TABLE IF NOT EXISTS vip_ai_calls (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    vip_user_id  INTEGER NOT NULL,
    model_key    TEXT NOT NULL,
    status       TEXT NOT NULL,
    prompt_chars INTEGER NOT NULL DEFAULT 0,
    reply_chars  INTEGER NOT NULL DEFAULT 0,
    latency_ms   INTEGER NOT NULL DEFAULT 0,
    error        TEXT NOT NULL DEFAULT '',
    created_at   DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_vip_ai_calls_user_time ON vip_ai_calls (vip_user_id, created_at);

-- AI 应用的功能开关：与现有 6 个功能并列，管理员可一键停用。
-- 关闭后 VIP 的 /vip/ai/chat 直接 403，且不消耗任何次数。
INSERT OR IGNORE INTO feature_flags (feature_key, name, enabled, updated_at) VALUES
    ('ai_app', 'AI 应用（VIP）', 1, CURRENT_TIMESTAMP);
