-- ---------------------------------------------------------------------------
-- 025_index_position
--
-- 用途: 指数位置分析（沪深300 / 中证500）的估值与利率底座。
--
-- index_valuation_daily
--   pe_ttm          中证官网滚动市盈率历史（/perf/indexCsiDsPe，2011-06-28 起）
--   pb / dividend_yield  中证官网当日估值快照（/data-service/indexValuation），
--                   快照只给当天值，因此这两列从启用之日起逐日累积
--   口径提醒: 快照里的 pe 是静态市盈率，与 pe_ttm 不同源，**不写入 pe_ttm**
--
-- treasury_yield_daily
--   10 年期国债收益率（东财 RPTA_WEB_TREASURYYIELD，字段 EMM00166466），
--   用于股债利差 = 指数股息率 − 10 年国债收益率
--
-- 主键: (index_code, trade_date) / (trade_date)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS index_valuation_daily (
    index_code     TEXT     NOT NULL,
    trade_date     TEXT     NOT NULL,
    pe_ttm         TEXT,
    pb             TEXT,
    dividend_yield TEXT,
    source         TEXT     NOT NULL,
    updated_at     DATETIME NOT NULL,
    PRIMARY KEY (index_code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_index_valuation_date
    ON index_valuation_daily (trade_date);

CREATE TABLE IF NOT EXISTS treasury_yield_daily (
    trade_date TEXT     NOT NULL,
    yield_10y  TEXT,
    source     TEXT     NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (trade_date)
);
