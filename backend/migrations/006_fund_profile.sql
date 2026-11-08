-- ---------------------------------------------------------------------------
-- 006_fund_profile
--
-- 用途: 缓存基金档案卡（概况页解析结果）。
--
-- 为什么单独一张表而不是往 funds 里加 30 列:
--   档案字段多且上游会增减（阶段收益、经理、规模、资产配置、持有人结构...），
--   每个字段建列会让每次上游改字段都要写迁移。这里把已校验的 JSON 整段存下，
--   由 DTO 负责结构收窄；字段增删只影响解析与前端渲染，不动数据库结构。
--
-- 口径: payload 存的是 FundProfile(**去除 fromCache**) 的 JSON。
--       fromCache 是请求级状态，不能写进缓存，否则第二次会永远返回 True。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fund_profiles (
    fund_code   TEXT     PRIMARY KEY REFERENCES funds (code) ON DELETE CASCADE,
    payload     TEXT     NOT NULL,
    updated_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
