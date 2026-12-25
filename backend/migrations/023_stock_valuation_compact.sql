-- =============================================================================
--  023_stock_valuation_compact
--
--  方案 A：压缩板块估值底座 stock_valuation_daily（原表 + 索引约 1.3 GB）
--    · 板块名从逐行重复的 TEXT 拆到 sector_board 维度表，本表存整型 board_id
--    · pe_ttm / pb_mrq 以 1e6 定点整数存储（原 6 位小数）
--      total_mv 以 1e2 定点整数存储（原 2 位小数），数值语义仍为精确 Decimal
--    · 去掉不参与计算的 stock_name 与逐行 updated_at
--    · 主键 (code, trade_date) 在 SQLite 上用 WITHOUT ROWID，省掉一份与表
--      等大的自动主键索引；索引改为 (board_id, trade_date) 与 (trade_date)
--    · 顺带清理无效/过期数据：
--      - 未被任何同花顺行业认领的板块行（sw_boards 映射之外的申万板块）
--      - 早于 5 年目标窗口（_calendar_span(1250)=1952 天）的历史行
--
--  定点转换用 ROUND(x * scale)：实测原值 PE/PB 最多 6 位小数、总市值 2 位
--  小数，双精度 ulp 远小于 0.5，四舍五入后整数与 Decimal 精确值一致。
--  执行后由迁移器按空闲页比例决定是否 VACUUM 回收磁盘文件。
-- =============================================================================

CREATE TABLE IF NOT EXISTS sector_board (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(64) NOT NULL UNIQUE
);

INSERT OR IGNORE INTO sector_board (name)
SELECT DISTINCT board_name
FROM stock_valuation_daily
WHERE board_name IS NOT NULL AND TRIM(board_name) <> '';

CREATE TABLE stock_valuation_daily_new (
    code       VARCHAR(16) NOT NULL,
    trade_date VARCHAR(10) NOT NULL,
    board_id   INTEGER NOT NULL REFERENCES sector_board (id),
    pe_ttm     BIGINT,
    pb_mrq     BIGINT,
    total_mv   BIGINT,
    PRIMARY KEY (code, trade_date)
) WITHOUT ROWID;

INSERT INTO stock_valuation_daily_new (code, trade_date, board_id, pe_ttm, pb_mrq, total_mv)
SELECT
    s.code,
    s.trade_date,
    b.id,
    CAST(ROUND(CAST(s.pe_ttm AS REAL) * 1000000.0) AS INTEGER),
    CAST(ROUND(CAST(s.pb_mrq AS REAL) * 1000000.0) AS INTEGER),
    CAST(ROUND(CAST(s.total_mv AS REAL) * 100.0) AS INTEGER)
FROM stock_valuation_daily s
JOIN sector_board b ON b.name = s.board_name
WHERE s.board_name IS NOT NULL
  AND TRIM(s.board_name) <> ''
  AND s.trade_date >= date('now', 'localtime', '-1952 days')
  AND (
      (SELECT COUNT(*) FROM sector_catalog WHERE TRIM(sw_boards) <> '') = 0
      OR instr(
          ',' || (SELECT group_concat(sw_boards, ',') FROM sector_catalog) || ',',
          ',' || s.board_name || ','
      ) > 0
  );

DROP TABLE stock_valuation_daily;

ALTER TABLE stock_valuation_daily_new RENAME TO stock_valuation_daily;

CREATE INDEX ix_stock_valuation_board_date
    ON stock_valuation_daily (board_id, trade_date);

CREATE INDEX ix_stock_valuation_date
    ON stock_valuation_daily (trade_date);
