-- ---------------------------------------------------------------------------
-- 017_backup
--
-- 应用配置备份 / 自动备份（管理员功能）。
--
-- 设计要点：
--   1. backup_settings 是"单行配置表"（id 恒为 1），避免多次插入产生歧义；
--      字段改动一律 UPDATE，不新增行。
--   2. 远程存储密码与厂商密钥共用 secretbox 加密（AUTH_SECRET_KEY 派生密钥），
--      接口只回 hasPassword，不回显明文，也不写日志。
--   3. backup_records 只记结果（成功/失败、文件名、落点、耗时），不存备份内容本身；
--      备份包是一份 zip，内含 manifest.json + config.json + data/*.json。
--   4. 调度靠进程内定时器（不创建 Windows 计划任务），只在管理端口 8849 的进程里跑，
--      避免 public/admin 两个进程重复备份。
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS backup_settings (
    id                  INTEGER PRIMARY KEY,
    enabled             INTEGER NOT NULL DEFAULT 0,
    frequency           TEXT NOT NULL DEFAULT 'daily',
    time_of_day         TEXT NOT NULL DEFAULT '02:00',
    weekday             INTEGER NOT NULL DEFAULT 1,
    day_of_month        INTEGER NOT NULL DEFAULT 1,
    retention           INTEGER NOT NULL DEFAULT 7,
    target_type         TEXT NOT NULL DEFAULT 'local',
    local_dir           TEXT NOT NULL DEFAULT './backups',
    remote_host         TEXT NOT NULL DEFAULT '',
    remote_port         INTEGER NOT NULL DEFAULT 0,
    remote_user         TEXT NOT NULL DEFAULT '',
    remote_password_enc TEXT NOT NULL DEFAULT '',
    remote_path         TEXT NOT NULL DEFAULT '',
    remote_secure       INTEGER NOT NULL DEFAULT 0,
    include_config      INTEGER NOT NULL DEFAULT 1,
    include_db          INTEGER NOT NULL DEFAULT 1,
    db_scope            TEXT NOT NULL DEFAULT 'config',
    updated_at          DATETIME NOT NULL,
    last_run_at         DATETIME,
    last_status         TEXT NOT NULL DEFAULT '',
    last_message        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS backup_records (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   DATETIME NOT NULL,
    finished_at  DATETIME,
    trigger_type TEXT NOT NULL DEFAULT 'manual',
    status       TEXT NOT NULL DEFAULT 'running',
    file_name    TEXT NOT NULL DEFAULT '',
    size_bytes   INTEGER NOT NULL DEFAULT 0,
    target_type  TEXT NOT NULL DEFAULT 'local',
    location     TEXT NOT NULL DEFAULT '',
    message      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_backup_records_created ON backup_records (created_at);
