-- ---------------------------------------------------------------------------
-- 004_metrics_coverage
--
-- 用途: 新增 metrics_coverage 表，记录每只股票「已成功向上游取过数的请求窗口」，
--       供缓存充分性判定使用。
--
-- 背景（原始缺陷）:
--       daily_metrics 只记录「有哪些行」，不记录「问过哪些区间」。原实现仅凭
--       「最新一行是否贴近查询终点」判断缓存是否充分，于是：
--           首次查询 3 年 -> 落库 2023-10 起
--           改查 10 年   -> 区间内已有行且末端新鲜，被判「缓存充分」-> 不回源
--                        -> 图表被静默截断在 2023-10，用户无从察觉
--       行数少不等于数据缺，也可能只是当初只问了那么长。必须把「请求过的窗口」
--       单独记下来，才能区分「上游没有更早的数据」与「我们从来没问过更早的数据」。
--
-- 关键口径（不要改成「返回数据的最早/最晚日期」）:
--       start_date / end_date 记的是**请求窗口**，不是返回序列的边界。
--       若记成后者，「只问了 3 年」会被永久固化成「该股最早只有 3 年数据」，
--       缺陷被写进数据库且再也无法自愈。
--
-- 合并规则见 app/repository/coverage_repo.py 的 mark()。
--
-- 主键 stock_id: 每股一行（应用侧维护窗口并集），无需额外索引。
-- 幂等: 全部 IF NOT EXISTS。
-- 目标数据库: SQLite (已开启 WAL)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS metrics_coverage (
    stock_id   INTEGER  PRIMARY KEY REFERENCES stocks (id) ON DELETE CASCADE,
    start_date DATETIME NOT NULL,
    end_date   DATETIME NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
