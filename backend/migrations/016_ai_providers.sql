-- ---------------------------------------------------------------------------
-- 016_ai_providers
--
-- 管理员可配置的大模型厂商（AI 分析分支）。
--
-- 设计要点：
--   1. 一个"厂商配置"= 一套 BaseURL + 密钥 + 超时。同一厂商可建多条
--      （例如阿里云百炼的北京与新加坡 endpoint、两个不同账号）。
--   2. 密钥**不以明文入库**：api_key_enc 是经 AUTH_SECRET_KEY 派生的
--      keystream 加密 + HMAC 校验后的密文（标准库实现，见 app/util/secrets.py），
--      api_key_hint 只存末四位供界面回显。
--   3. 模型挂在厂商下（vip_models.provider_id）。model_key 是全局唯一的
--      "授权标识"，upstream_model 才是真正发给厂商的模型名 —— 不同厂商
--      有同名模型（qwen-plus 在百炼与硅基流动都有）时，model_key 加后缀区分，
--      调用时仍发原名。
--   4. 015 里预置的 3 个占位模型没有厂商归属、无法真正调用，这里清掉；
--      本分支尚未产生 VIP 数据，清理不损失用户配置。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ai_providers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor          TEXT NOT NULL,
    name            TEXT NOT NULL,
    base_url        TEXT NOT NULL,
    api_key_enc     TEXT NOT NULL DEFAULT '',
    api_key_hint    TEXT NOT NULL DEFAULT '',
    enabled         INTEGER NOT NULL DEFAULT 1,
    is_local        INTEGER NOT NULL DEFAULT 0,
    timeout_seconds INTEGER NOT NULL DEFAULT 60,
    extra_json      TEXT NOT NULL DEFAULT '{}',
    created_at      DATETIME NOT NULL,
    updated_at      DATETIME NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ai_providers_vendor ON ai_providers (vendor);

ALTER TABLE vip_models ADD COLUMN provider_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vip_models ADD COLUMN upstream_model TEXT NOT NULL DEFAULT '';
ALTER TABLE vip_models ADD COLUMN context_window INTEGER NOT NULL DEFAULT 131072;
ALTER TABLE vip_models ADD COLUMN reasoning TEXT NOT NULL DEFAULT 'off';
ALTER TABLE vip_models ADD COLUMN temperature TEXT NOT NULL DEFAULT '';
ALTER TABLE vip_models ADD COLUMN max_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vip_models ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0;

DELETE FROM vip_user_models
 WHERE model_key IN (SELECT model_key FROM vip_models WHERE provider_id = 0);

DELETE FROM vip_models WHERE provider_id = 0;
