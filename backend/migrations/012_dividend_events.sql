-- ---------------------------------------------------------------------------
-- 012_dividend_events
--
-- 用途: 长期保存已实施的现金分红事件。
--
-- 为什么单独建表:
--   分红是慢变的历史事实（除息日 + 报告期 + 每股税前派息），值得长期保留。
--   此前只放在 market_cache 的 dividend:{code} 里，24 小时到期就被整段覆盖，
--   既没有结构化查询能力，也留不下历史版本。
--   现在仍保留 market_cache 键作为「24 小时内已回源」的新鲜度标记，
--   事件明细落到本表，回源时 upsert，不删旧数据。
--
-- 主键: (code, ex_date, report_date) —— 同一天除息的不同报告期分开存。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS dividend_events (
    code        TEXT NOT NULL,
    ex_date     TEXT NOT NULL,   -- ISO YYYY-MM-DD
    report_date TEXT NOT NULL,   -- ISO YYYY-MM-DD
    per_share   TEXT NOT NULL,   -- 每股税前现金分红，十进制字符串
    source      TEXT NOT NULL DEFAULT 'eastmoney:RPT_SHAREBONUS_DET',
    updated_at  DATETIME NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_dividend_events_code_ex
    ON dividend_events (code, ex_date);
