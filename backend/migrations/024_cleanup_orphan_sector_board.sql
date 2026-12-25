-- =============================================================================
--  024_cleanup_orphan_sector_board
--
--  清理 sector_board 中未被 stock_valuation_daily 引用的孤立板块行。
--  023 迁移先把所有 board_name 写入维度表、再按同花顺行业认领关系过滤底座，
--  因此两台线上库各残留 12 个孤立板块（如 饲料、饰品、休闲食品 等）。
--  这些行不参与任何聚合，删掉不影响 stock_valuation_daily 外键。
--  纯数据迁移，非 SQLite 后端也可安全执行（表已存在则无行可删）。
-- =============================================================================

DELETE FROM sector_board
WHERE NOT EXISTS (
    SELECT 1
    FROM stock_valuation_daily s
    WHERE s.board_id = sector_board.id
);
