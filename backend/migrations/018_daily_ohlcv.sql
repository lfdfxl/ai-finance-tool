-- ---------------------------------------------------------------------------
-- 018_daily_ohlcv
--
-- 用途: 缓存指数与个股的日线 OHLCV（含成交量、成交额），供「大盘量能」图使用。
--
-- 为什么不复用已有表:
--   - index_daily 只存 close_price（智能定投用），没有成交量/成交额；
--   - price_daily 只存个股 close（股息率用），同样没有量能；
--   - market_cache 是 key->JSON 的短期缓存，装不下 5 年逐日序列。
--   量能图需要「逐日成交量 + 成交额」，只能单独建表。
--
-- 设计:
--   - 主键 (kind, code, trade_date)：同一标的同一交易日一行，重复取数 upsert；
--   - volume 统一存**股**（同花顺给股，东财给手，入库前 ×100 归一）；
--   - amount 存**元**；
--   - 数值用 TEXT 存十进制字符串（项目惯例，避免浮点误差）；
--   - amount 允许为空：腾讯备份源不提供成交额，插入时用 COALESCE 保留已有非空值，
--     等东财恢复后增量更新会自动补上，不会被空值覆盖。
--
-- 增量策略由服务层控制：库里末端已覆盖到最近交易日就零网络，
-- 否则只补缺失年份（同花顺按年分文件，一年一次请求，天然幂等）。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS daily_ohlcv (
    kind        TEXT     NOT NULL,              -- INDEX / STOCK
    code        TEXT     NOT NULL,              -- 指数 SH000001 / 个股 600519
    trade_date  TEXT     NOT NULL,              -- YYYY-MM-DD
    open        TEXT,
    high        TEXT,
    low         TEXT,
    close       TEXT,
    volume      TEXT,                           -- 股
    amount      TEXT,                           -- 元，可能为空
    source      TEXT     NOT NULL,              -- 数据来源标识
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_daily_ohlcv_lookup
    ON daily_ohlcv (kind, code, trade_date);
