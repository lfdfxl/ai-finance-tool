-- ---------------------------------------------------------------------------
-- 022_fund_events
--
-- 用途: 长期保存基金的分红与份额折算/拆分事件（来源：F10 分红送配页）。
--
-- 为什么单独建表:
--   定投「现金分红」口径需要知道「哪天分红、每份分多少、哪天份额折算」。
--   此前从「累计净值 − 单位净值」的差分推断，只在从未拆分/折算的基金上成立：
--   份额分拆后累计净值与单位净值差额随净值每天波动，每个上涨日都会被误判为
--   派现（512890 五年 1212 个净值日里误记 633 天，现金分红方案虚高数倍）。
--   事件是慢变的历史事实，值得长期落库，不能靠净值序列猜。
--
-- 主键: (fund_code, event_date, event_type)
--   event_type = DIVIDEND 现金分红（value 为每份现金，元）
--   event_type = SPLIT    份额折算/分拆（value 为 1 份折算后份额数，1:2 记 2）
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fund_events (
    fund_code  TEXT     NOT NULL REFERENCES funds (code) ON DELETE CASCADE,
    event_date DATETIME NOT NULL,
    event_type TEXT     NOT NULL,
    value      TEXT     NOT NULL,
    PRIMARY KEY (fund_code, event_date, event_type)
);

CREATE INDEX IF NOT EXISTS ix_fund_events_code_date
    ON fund_events (fund_code, event_date);
