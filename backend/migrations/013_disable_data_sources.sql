-- ---------------------------------------------------------------------------
-- 013_disable_data_sources
--
-- 用途: 停用运行时从未读写的 data_sources 合规登记表。
--
-- 事实: 001/003/005/007 只塞了 6 行种子数据，全仓库没有任何 repository /
--       service / controller 读写它；datasource/base.py 等处的注释所说的
--       「供 data_sources 表登记」从未真正实现。
-- 处理: **重命名保留数据**，不 DROP、不 DELETE，随时可以改回来。
--       同时从 models.py 的 ALL_TABLES 移除，避免 create_all 又把它建回来。
-- ---------------------------------------------------------------------------

ALTER TABLE data_sources RENAME TO data_sources_disabled;
