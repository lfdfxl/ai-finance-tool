-- ---------------------------------------------------------------------------
-- 007_index_daily
--
-- 用途: 缓存智能定投（慧定投式）参考指数的日线收盘价。
--
-- 为什么需要: 慧定投的扣款率由「T-1 日指数收盘价 / 指数 N 日均线 / 近 10 日振幅」
--       三个量决定。均线 500 日需要至少 500 个交易日预热，回测起点之前还得有
--       一大段历史，因此指数必须整段缓存而不能只取回测窗口。
--
-- 口径: close_price 为**不复权**指数收盘点位，TEXT 存 Decimal 字符串（沿用
--       daily_metrics 的精度约定）。指数不看估值、不做复权，点位即可。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS index_daily (
    index_code   TEXT     NOT NULL,
    trade_date   DATETIME NOT NULL,
    close_price  TEXT,
    PRIMARY KEY (index_code, trade_date)
);

CREATE INDEX IF NOT EXISTS ix_index_daily_date ON index_daily (trade_date);

INSERT INTO data_sources (name, type, base_url, license_note, enabled)
VALUES ('eastmoney:index-kline', 'PUBLIC_API', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', '东方财富公开行情接口，用于智能定投参考指数（沪深300 / 中证500 / 创业板指）的日线收盘点位。无需登录，非官方承诺的开放 API，生产部署前请替换为已签署授权协议的数据源。', 1)
ON CONFLICT (name) DO NOTHING;
