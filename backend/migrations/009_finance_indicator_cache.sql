-- ---------------------------------------------------------------------------
-- 009_finance_indicator_cache
--
-- 用途: 缓存东财 F10「主要财务指标」的原始记录，避免每次打开页面都回源。
--
-- 为什么要缓存原始行而不是渲染结果:
--   行业模板（通用/银行/保险/证券）可能调整，缓存原始行后换模板无需重新回源；
--   同时保留上游全部字段，便于以后补充新指标。
--
-- 主键: 证券代码（A 股 6 位，不含市场后缀）
-- TTL : 由服务层控制（默认 24 小时）；财报按季度更新，无需更短。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS finance_indicator_cache (
    code        TEXT     PRIMARY KEY,
    payload     TEXT     NOT NULL,   -- FinanceCachePayload 的 JSON
    updated_at  DATETIME NOT NULL
);
