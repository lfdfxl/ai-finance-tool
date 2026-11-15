-- ---------------------------------------------------------------------------
-- 011_price_daily
--
-- 用途: 本地积累已查询证券的日线收盘价，查询时只增量补最新，
--       避免每次都回源（新浪/腾讯实测 0.5~3 秒，且公开接口有被限流的风险）。
--
-- 设计:
--   - 主键 (market, code, trade_date)：同一证券同一交易日只有一行，重复查询 upsert；
--   - close 用 TEXT 存十进制字符串（项目惯例，避免浮点误差）；
--   - 增量策略由服务层控制：本地最新日期 >= 最近交易日 就零网络直接用，
--     否则只回源最近 500 根合并进来。
--
-- 股息率不单独建表：它是「分红 × 股价」的派生数据，纯计算 <1ms，
-- 存表反而要在分红或股价更新后做失效管理，得不偿失。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS price_daily (
    market      TEXT NOT NULL,
    code        TEXT NOT NULL,
    trade_date  TEXT NOT NULL,
    close       TEXT NOT NULL,
    PRIMARY KEY (market, code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_price_daily_range
    ON price_daily (market, code, trade_date);
