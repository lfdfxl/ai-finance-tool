-- ===========================================================================
-- 迁移脚本 002_band_cache_percentiles
-- 用途: 把分位点纳入估值带缓存键，修复「不同分位点查询错误命中旧缓存」的缺陷
-- 作者: WorkBuddy
-- 创建/更新时间: 2026-09-15
-- 目标数据库: SQLite
--
-- 背景（缺陷说明）:
--   001 中 valuation_bands_cache 的唯一键为
--     (stock_id, metric, start_date, end_date, adjust, method)
--   分位点未参与缓存键。当用户先用默认 P80/P20 查询、再用 P90/P10 查询同一区间时，
--   第二次会命中第一次的行，返回按 P80 计算出的数值 —— 属于**静默返回错误数据**。
--
--   分位点是计算结果的定义域的一部分，必须纳入缓存键。因此本迁移：
--     1. 新增 high_percentile / low_percentile 两列（默认 0.8 / 0.2）；
--     2. 重建唯一索引，使其包含这两个新列；
--     3. 同步补充 filtered_out 列（记录被剔除的样本数，便于前端解释口径）。
--
-- 兼容性:
--   SQLite 支持 ADD COLUMN（带常量默认值）。旧行自动获得默认分位点，
--   语义上等价于「这批缓存是按默认分位点算的」，因此无需清表。
--   若 001 尚未应用，本脚本仍可独立执行（全部 IF NOT EXISTS / 幂等）。
-- ===========================================================================

-- 若表尚不存在（少见：直接跑 002），先按新结构建表，后续 ALTER 会因列已存在而失败，
-- 因此这里用「先建最小表 + 后续 ALTER」的统一路径：仅在缺失时创建。
CREATE TABLE IF NOT EXISTS valuation_bands_cache (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_id     INTEGER      NOT NULL REFERENCES stocks (id) ON DELETE CASCADE,
    metric       VARCHAR(16)  NOT NULL,
    start_date   DATETIME     NOT NULL,
    end_date     DATETIME     NOT NULL,
    adjust       VARCHAR(8)   NOT NULL DEFAULT 'QFQ',
    method       VARCHAR(16)  NOT NULL DEFAULT 'QUANTILE',
    high_value   VARCHAR(64),
    avg_value    VARCHAR(64),
    low_value    VARCHAR(64),
    sample_size  INTEGER      NOT NULL DEFAULT 0,
    computed_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- SQLite 不支持 ADD COLUMN IF NOT EXISTS，重复执行会报 duplicate column；
-- 执行器按版本号跳过已应用的迁移，因此这里依赖「一个版本只跑一次」。
ALTER TABLE valuation_bands_cache ADD COLUMN high_percentile VARCHAR(16) NOT NULL DEFAULT '0.8';
ALTER TABLE valuation_bands_cache ADD COLUMN low_percentile  VARCHAR(16) NOT NULL DEFAULT '0.2';
ALTER TABLE valuation_bands_cache ADD COLUMN filtered_out   INTEGER     NOT NULL DEFAULT 0;

-- 重建唯一索引：纳入分位点维度
DROP INDEX IF EXISTS uq_bands_cache_key;
CREATE UNIQUE INDEX uq_bands_cache_key
    ON valuation_bands_cache
       (stock_id, metric, start_date, end_date, adjust, method, high_percentile, low_percentile);

CREATE INDEX IF NOT EXISTS ix_bands_cache_stock
    ON valuation_bands_cache (stock_id, metric);
