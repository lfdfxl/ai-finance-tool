-- ===========================================================================
-- 迁移脚本 001_init
-- 用途: 初始化 AI 金融数据工具的全部表结构、索引与基础字典数据
-- 作者: WorkBuddy
-- 创建/更新时间: 2026-09-15
-- 目标数据库: SQLite (已开启 WAL)
--
-- 说明:
--   1. 金额/价格/PE/PB 列一律使用 TEXT 存储 Decimal 字符串，
--      避免 SQLite 无原生 DECIMAL 类型导致 IEEE754 浮点精度损失。
--      应用层通过 app.db.types.DecimalText 做双向转换。
--   2. 所有时间列以 UTC naive datetime 存储（应用层负责时区展示换算）。
--   3. 本脚本幂等：全部使用 IF NOT EXISTS。
-- ===========================================================================

-- ---------------------------------------------------------------------------
-- 1. stocks 股票基础信息
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stocks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    market      VARCHAR(16)  NOT NULL,                          -- A_SHARE / HK
    code        VARCHAR(16)  NOT NULL,                          -- A股6位 / 港股5位
    name        VARCHAR(64)  NOT NULL,
    pinyin      VARCHAR(32),                                    -- 拼音首字母（大写）
    currency    VARCHAR(8)   NOT NULL DEFAULT 'CNY',             -- CNY / HKD
    status      VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE',          -- ACTIVE / DELISTED
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_stocks_market_code ON stocks (market, code);
CREATE INDEX IF NOT EXISTS ix_stocks_name   ON stocks (name);
CREATE INDEX IF NOT EXISTS ix_stocks_pinyin ON stocks (pinyin);

-- ---------------------------------------------------------------------------
-- 2. daily_metrics 日频指标
--    唯一键 (stock_id, trade_date)：保证同股同日一条，支持幂等 upsert
--    口径固化：close_price = 不复权；adjusted_close = 前复权
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS daily_metrics (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id        INTEGER      NOT NULL REFERENCES stocks (id) ON DELETE CASCADE,
    trade_date      DATETIME     NOT NULL,
    close_price     VARCHAR(64),                                -- 不复权收盘价
    adjusted_close  VARCHAR(64),                                -- 前复权收盘价
    pe_ttm          VARCHAR(64),                                -- 市盈率 TTM，亏损为负
    pb_mrq          VARCHAR(64),                                -- 市净率 MRQ
    source          VARCHAR(32)  NOT NULL,                      -- 数据来源标识
    is_sample       BOOLEAN      NOT NULL DEFAULT 0,            -- 是否示例数据
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_daily_metrics_stock_date
    ON daily_metrics (stock_id, trade_date);
CREATE INDEX IF NOT EXISTS ix_daily_metrics_stock_date
    ON daily_metrics (stock_id, trade_date);

-- ---------------------------------------------------------------------------
-- 3. search_histories 匿名搜索历史
--    去重键 (client_id, market, code)：同用户重复搜索同一标的只保留最新一条
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS search_histories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id   VARCHAR(64)  NOT NULL,                          -- 前端 UUID4，匿名
    stock_id    INTEGER      REFERENCES stocks (id) ON DELETE SET NULL,
    market      VARCHAR(16)  NOT NULL,
    code        VARCHAR(16)  NOT NULL,
    name        VARCHAR(64)  NOT NULL,
    searched_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_search_histories_client_time
    ON search_histories (client_id, searched_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_search_hist_client_stock
    ON search_histories (client_id, market, code);

-- ---------------------------------------------------------------------------
-- 4. valuation_bands_cache 估值带缓存
--    缓存键 (stock_id, metric, start_date, end_date, adjust, method)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS valuation_bands_cache (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id     INTEGER      NOT NULL REFERENCES stocks (id) ON DELETE CASCADE,
    metric       VARCHAR(16)  NOT NULL,                         -- PRICE / PE / PB
    start_date   DATETIME     NOT NULL,
    end_date     DATETIME     NOT NULL,
    adjust       VARCHAR(8)   NOT NULL DEFAULT 'QFQ',            -- QFQ / NONE / HFQ
    method       VARCHAR(16)  NOT NULL DEFAULT 'QUANTILE',
    high_value   VARCHAR(64),                                   -- 默认 P80
    avg_value    VARCHAR(64),                                   -- 默认 P50
    low_value    VARCHAR(64),                                   -- 默认 P20
    sample_size  INTEGER      NOT NULL DEFAULT 0,
    computed_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_bands_cache_key
    ON valuation_bands_cache (stock_id, metric, start_date, end_date, adjust, method);
CREATE INDEX IF NOT EXISTS ix_bands_cache_stock
    ON valuation_bands_cache (stock_id, metric);

-- ---------------------------------------------------------------------------
-- 5. data_sources 数据源登记（合规档案）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS data_sources (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         VARCHAR(64)  NOT NULL,
    type         VARCHAR(32)  NOT NULL,                         -- OFFICIAL / PUBLIC_API / SAMPLE
    base_url     VARCHAR(255) NOT NULL DEFAULT '',
    license_note VARCHAR(512) NOT NULL DEFAULT '',
    enabled      BOOLEAN      NOT NULL DEFAULT 1,
    updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_data_sources_name ON data_sources (name);

-- ---------------------------------------------------------------------------
-- 字典数据：登记本期已接入的数据源及其授权说明
-- ---------------------------------------------------------------------------
-- 注意: SQLite 不支持跨行隐式拼接字符串字面量（需用 || 显式连接），
--       故此处 license_note 一律写成单行字面量。
INSERT INTO data_sources (name, type, base_url, license_note, enabled)
VALUES ('gfskills', 'OFFICIAL', 'https://mcp-api.gf.com.cn/gf-skills/skills/mcp/call', '广发证券 GF Skills API，需授权 Key（控制台申请）。已授权商用数据源；当前提供证券代码检索、公司简况与估值快照，暂无历史日频序列接口。', 1)
ON CONFLICT (name) DO NOTHING;

INSERT INTO data_sources (name, type, base_url, license_note, enabled)
VALUES ('eastmoney', 'PUBLIC_API', 'https://push2his.eastmoney.com', '东方财富公开网页接口，无需登录。非其官方承诺的开放 API，可用性与使用条款由数据提供方决定；生产部署前应替换为已签署授权协议的数据源。', 1)
ON CONFLICT (name) DO NOTHING;

INSERT INTO data_sources (name, type, base_url, license_note, enabled)
VALUES ('sample', 'SAMPLE', '', '内置合成示例数据，非真实行情，无任何投资参考价值。仅用于离线演示与自动化测试。', 1)
ON CONFLICT (name) DO NOTHING;
