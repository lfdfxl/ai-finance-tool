-- ---------------------------------------------------------------------------
-- 005_fund
--
-- 用途: 基金模块的三张表 + 数据源合规登记。
--
-- 设计要点:
--   1. 基金是**独立于 stocks 的命名空间**。基金代码虽然也是 6 位数字，
--      但与 A 股代码会撞号（例如 510300 既是沪深300ETF 也是股票代码段）。
--      若复用 stocks 表并把基金塞进 Market.A_SHARE，会污染搜索、图表、
--      同业对比的每一条既有链路。因此单独建表，不改动 Market 枚举。
--   2. fund_nav 一行一个「基金 × 净值日期」，三种净值口径同时落库：
--      unit_nav       单位净值（申赎计价，分红日会跳水）
--      cumulative_nav 累计净值 = 单位净值 + 历次分红（走势图默认口径）
--      adjusted_nav   复权净值，由日增长率连乘还原，含分红再投资复利
--      全部以 TEXT 存 Decimal 字符串，与 daily_metrics 的精度约定一致。
--   3. fund_nav_coverage 记「成功回源过的**请求窗口**」，口径与
--      004_metrics_coverage 完全一致：只记请求区间，不记返回数据边界。
--      否则「只查过 3 年」会被固化成「这只基金最早只有 3 年数据」，
--      以后选 10 年就会静默截断——这正是缺陷 #14 的成因。
--
-- 合规: 天天基金（东方财富）为公开网页接口，无需登录、不涉及验证码绕过。
--       并非官方承诺的开放 API，生产部署前应替换为已签署授权协议的数据源。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS funds (
    code         TEXT     PRIMARY KEY,
    name         TEXT     NOT NULL,
    pinyin       TEXT     NOT NULL DEFAULT '',
    pinyin_full  TEXT     NOT NULL DEFAULT '',
    category     TEXT     NOT NULL DEFAULT '',
    updated_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_funds_name ON funds (name);
CREATE INDEX IF NOT EXISTS ix_funds_pinyin ON funds (pinyin);

CREATE TABLE IF NOT EXISTS fund_nav (
    fund_code       TEXT     NOT NULL REFERENCES funds (code) ON DELETE CASCADE,
    trade_date      DATETIME NOT NULL,
    unit_nav        TEXT,
    cumulative_nav  TEXT,
    adjusted_nav    TEXT,
    daily_growth    TEXT,
    PRIMARY KEY (fund_code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_fund_nav_date ON fund_nav (trade_date);

CREATE TABLE IF NOT EXISTS fund_nav_coverage (
    fund_code   TEXT     PRIMARY KEY REFERENCES funds (code) ON DELETE CASCADE,
    start_date  DATETIME NOT NULL,
    end_date    DATETIME NOT NULL,
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO data_sources (name, type, base_url, license_note, enabled)
VALUES ('tiantianfund', 'PUBLIC_API', 'https://fund.eastmoney.com/pingzhongdata/', '天天基金（东方财富）公开网页接口，提供基金全量清单、单位净值、累计净值与日增长率，无需登录。非其官方承诺的开放 API，可用性与使用条款由数据提供方决定，生产部署前应替换为已签署授权协议的数据源。', 1)
ON CONFLICT (name) DO NOTHING;
