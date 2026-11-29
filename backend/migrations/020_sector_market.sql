-- ---------------------------------------------------------------------------
-- 020_sector_market
--
-- 「大盘数据」二级模块「板块」：
--   · sector_catalog           同花顺行业目录 + 申万映射 + 聚合缓存覆盖信息
--   · stock_valuation_daily    全市场个股日估值（板块聚合底座，按日批量回填）
--   · sector_valuation_daily   板块平均/加权 PE、PB 日序列
--
-- 板块指数历史不另建表，复用 daily_ohlcv（kind=SECTOR）。
-- 板块成分不单独建表：个股所属行业由 stock_valuation_daily.board_name 给出，
-- 加上 sector_catalog.sw_boards 的映射即可归组，避免重复维护成分明细。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS sector_catalog (
    code                  VARCHAR(16) PRIMARY KEY,
    name                  VARCHAR(64) NOT NULL,
    sort_order            INTEGER NOT NULL DEFAULT 0,
    sw_boards             VARCHAR(255) NOT NULL DEFAULT '',
    valuation_start       VARCHAR(10),
    valuation_end         VARCHAR(10),
    valuation_updated_at  DATETIME,
    valuation_sample_size INTEGER NOT NULL DEFAULT 0,
    updated_at            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_valuation_daily (
    code       VARCHAR(16) NOT NULL,
    trade_date VARCHAR(10) NOT NULL,
    board_name VARCHAR(64),
    stock_name VARCHAR(64),
    pe_ttm     VARCHAR(32),
    pb_mrq     VARCHAR(32),
    total_mv   VARCHAR(48),
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_stock_valuation_date
    ON stock_valuation_daily (trade_date);

CREATE INDEX IF NOT EXISTS ix_stock_valuation_board_date
    ON stock_valuation_daily (board_name, trade_date);

CREATE TABLE IF NOT EXISTS sector_valuation_daily (
    sector_code  VARCHAR(16) NOT NULL,
    trade_date   VARCHAR(10) NOT NULL,
    avg_pe       VARCHAR(32),
    avg_pb       VARCHAR(32),
    weighted_pe  VARCHAR(32),
    weighted_pb  VARCHAR(32),
    sample_size  INTEGER NOT NULL DEFAULT 0,
    source       VARCHAR(32) NOT NULL,
    updated_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (sector_code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_sector_valuation_sector_date
    ON sector_valuation_daily (sector_code, trade_date);
