-- ---------------------------------------------------------------------------
-- 008_fund_search_history
--
-- 用途: 基金搜索历史（匿名 clientId 关联，去重保留最近 10 条）。
--
-- 为什么单独建表而不复用 stocks 的 search_histories:
--   那张表带 stock_id 外键与 market 字段，语义是「证券」；基金代码虽同为 6 位数字，
--   但市场标识完全不同，塞进去会污染股票搜索历史的去重与统计口径。
--
-- 去重键: (client_id, code) —— 同一用户重复搜同一只基金只留最新一条。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fund_search_histories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id     TEXT     NOT NULL,
    code          TEXT     NOT NULL,
    name          TEXT     NOT NULL,
    category      TEXT     NOT NULL DEFAULT '',
    searched_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_fund_search_hist_client_time
    ON fund_search_histories (client_id, searched_at);

CREATE UNIQUE INDEX IF NOT EXISTS uq_fund_search_hist_client_code
    ON fund_search_histories (client_id, code);
