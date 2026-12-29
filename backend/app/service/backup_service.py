"""应用配置 + 数据库的备份与恢复。

包结构（一个 zip，便于整体搬迁）::

    manifest.json          版本、时间、库类型、各表行数、是否含配置
    config.json            应用配置快照（账号 / 权限 / 厂商 / 模型 / .env 设置）
    data/<table>.json      数据库表内容（仅 includeDb）

设计取舍:
    - **不做 mysqldump / pg_dump**：目标机器不一定装客户端工具，且三种库要三套命令。
      改用 SQLAlchemy 逐表导出 JSON，SQLite / MySQL / PostgreSQL 一套代码通吃；
    - 备份在**临时目录**组装，传完即删，不在项目目录留中间文件；
    - 远程目标只负责上传，不负责清理历史（保留份数仅对本地目录生效）；
    - 包里含 API Key 与密码，落盘权限问题由部署方保证（文档已注明）。
"""

from __future__ import annotations

import json
import logging
import secrets
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import Database
from app.domain.models import Base, BackupRecordRow, BackupSettingRow, utcnow
from app.dto.backup import BackupSettingsRequest
from app.repository.backup_repo import BackupRepository
from app.service.config_snapshot import APP_VERSION, ConfigSnapshotService, dump_table
from app.util.secretbox import decrypt_secret, encrypt_secret, mask_secret
from app.util.transfer import TransferError, TransferTarget, probe, prune_local, upload

logger = logging.getLogger(__name__)

PACKAGE_FORMAT = "affin-backup"
PACKAGE_VERSION = 1
FILE_PREFIX = "affin-backup-"

#: 恢复时的单条目解压上限。配置/清单很小；单表按 256MB 封顶
#: （``dbScope=all`` 时最大的 price_daily 也就几十 MB）。
_MAX_SMALL_ENTRY = 8 * 1024 ** 2
_MAX_TABLE_ENTRY = 256 * 1024 ** 2

#: "all" 模式下额外备份/恢复的业务表（可回源重建的缓存也在内，便于整体搬迁）
BUSINESS_TABLES = (
    "stocks", "daily_metrics", "metrics_coverage", "search_histories",
    "valuation_bands_cache", "funds", "fund_nav", "fund_nav_coverage",
    "fund_events", "fund_profiles", "fund_search_histories", "finance_indicator_cache",
    "market_cache", "dividend_events", "price_daily", "index_daily",
    "daily_ohlcv", "sector_catalog", "sector_valuation_daily",
    "index_valuation_daily", "treasury_yield_daily",
    "vip_ai_calls",
)

#: 有 ORM 模型但不进备份的表（备份自身的元数据，恢复旧配置会把当前设置冲掉）。
BACKUP_EXCLUDED_TABLES = ("backup_settings", "backup_records")

#: 不跨库备份、可由本地数据自动重建的派生表：
#:  - stock_valuation_daily：一年约 140 万行，东财接口可重新拉取（约 7 分钟）；
#:  - sector_board：板块维度表（约 128 行），由 replace_day/_ensure_board_ids
#:    按需自动补建。它被 stock_valuation_daily.board_id 外键引用，若随备份
#:    整表替换并删除旧行，本地底座非空时会触发 FOREIGN KEY constraint failed；
#:    且其 id 映射只对本地底座有意义，本就不适合跨机器恢复。
REBUILDABLE_TABLES = ("stock_valuation_daily", "sector_board")

CONFIG_TABLE_NAMES = (
    "users", "role_module_permissions", "feature_flags", "ai_providers",
    "vip_users", "vip_models", "vip_user_models",
)


def _json_safe(value: Any) -> Any:
    """把数据库值转成可 JSON 序列化的形式（与快照导出保持同一规则）。"""
    from decimal import Decimal

    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        import base64

        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def to_local_naive(value: Optional[datetime]) -> Optional[datetime]:
    """把库里的 naive UTC 时间转成本地 naive 时间。

    调度比较必须与 ``datetime.now()`（本地）同一口径：直接拿 UTC 时间当参考点，
    在 UTC+8 下会差 8 小时，可能把"已经跑过"判定成"还没跑"，造成重复备份。

    Args:
        value: 数据库读出的时间（naive 视为 UTC）。

    Returns:
        本地 naive 时间；None 原样返回。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().replace(tzinfo=None)


def local_iso(value: Optional[datetime]) -> Optional[str]:
    """把库里的 naive UTC 时间转成本机时区的 ISO 串（界面直接展示）。

    Args:
        value: 数据库读出的时间，可能为 None。

    Returns:
        形如 ``2026-11-26T21:47:49+08:00`` 的字符串；None 原样返回。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().isoformat(timespec="seconds")


def _parse_time(value: str) -> Tuple[int, int]:
    """解析 ``HH:MM``，非法时退回 02:00。"""
    try:
        hour, minute = value.strip().split(":")
        return max(0, min(23, int(hour))), max(0, min(59, int(minute)))
    except (ValueError, AttributeError):
        return 2, 0


def next_run_at(row: BackupSettingRow, reference: Optional[datetime] = None) -> Optional[datetime]:
    """计算 ``reference`` 之后的第一个触发时刻（纯函数，便于测试）。

    Args:
        row: 备份配置。
        reference: 参考时间（通常是上次执行时间或配置更新时间）。

    Returns:
        下一次触发时间；``enabled=False`` 时返回 None。
    """
    if not row.enabled:
        return None
    ref = reference or datetime.now()
    hour, minute = _parse_time(row.time_of_day)

    if row.frequency == "daily":
        candidate = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return candidate if candidate > ref else candidate + timedelta(days=1)

    if row.frequency == "weekly":
        target_weekday = max(0, min(6, (row.weekday or 1) - 1))  # 1=周一 → 0
        candidate = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
        delta = (target_weekday - candidate.weekday()) % 7
        candidate += timedelta(days=delta)
        return candidate if candidate > ref else candidate + timedelta(days=7)

    # monthly：日号限制在 1-28，避免 2 月缺日
    day = max(1, min(28, row.day_of_month or 1))
    candidate = ref.replace(day=1, hour=hour, minute=minute, second=0, microsecond=0)
    candidate = candidate.replace(day=day)
    if candidate > ref:
        return candidate
    year = ref.year + (1 if ref.month == 12 else 0)
    month = 1 if ref.month == 12 else ref.month + 1
    return candidate.replace(year=year, month=month, day=day)


class BackupService:
    """备份配置读写、执行、恢复。"""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        snapshot: Optional[ConfigSnapshotService] = None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.snapshot = snapshot or ConfigSnapshotService(settings)
        # 同一时刻只允许一个备份：手动连点 + 自动任务撞上时会同时导两份大表
        self._run_lock = threading.Lock()

    # ------------------------------------------------------------------ 配置

    def target_from_row(self, row: BackupSettingRow) -> TransferTarget:
        """把配置行转成传输目标（解密远程密码）。"""
        return TransferTarget(
            kind=row.target_type,
            local_dir=row.local_dir,
            host=row.remote_host,
            port=row.remote_port,
            user=row.remote_user,
            password=decrypt_secret(row.remote_password_enc, self.settings.auth_secret_key) or "",
            path=row.remote_path,
            secure=bool(row.remote_secure),
        )

    def target_from_request(self, req: BackupSettingsRequest, row: Optional[BackupSettingRow] = None) -> TransferTarget:
        """把请求参数转成传输目标；密码留空时沿用已保存的。"""
        password = req.remotePassword
        if not password and row is not None:
            password = decrypt_secret(row.remote_password_enc, self.settings.auth_secret_key) or ""
        return TransferTarget(
            kind=req.targetType,
            local_dir=req.localDir,
            host=req.remoteHost,
            port=req.remotePort,
            user=req.remoteUser,
            password=password,
            path=req.remotePath,
            secure=req.remoteSecure,
        )

    def view(self) -> Dict[str, Any]:
        """当前配置（密码脱敏）+ 下次执行时间。"""
        with self.database.transaction() as session:
            repo = BackupRepository(session)
            row = repo.settings()
            reference = to_local_naive(row.last_run_at or row.updated_at)
            nxt = next_run_at(row, reference) if row.enabled else None
            folder = self.target_from_row(row).local_path()
            return {
                "enabled": bool(row.enabled),
                "frequency": row.frequency,
                "timeOfDay": row.time_of_day,
                "weekday": row.weekday,
                "dayOfMonth": row.day_of_month,
                "retention": row.retention,
                "targetType": row.target_type,
                "localDir": row.local_dir,
                "remoteHost": row.remote_host,
                "remotePort": row.remote_port,
                "remoteUser": row.remote_user,
                "remotePath": row.remote_path,
                "remoteSecure": bool(row.remote_secure),
                "hasPassword": bool(row.remote_password_enc),
                "includeConfig": bool(row.include_config),
                "includeDb": bool(row.include_db),
                "dbScope": row.db_scope,
                "updatedAt": local_iso(row.updated_at),
                "lastRunAt": local_iso(row.last_run_at),
                "lastStatus": row.last_status,
                "lastMessage": row.last_message,
                "nextRunAt": nxt.isoformat() if nxt else None,
                "backupDir": str(folder),
            }

    def save(self, req: BackupSettingsRequest) -> Dict[str, Any]:
        """保存配置；密码留空表示沿用旧值。"""
        self._validate(req)
        with self.database.transaction() as session:
            repo = BackupRepository(session)
            row = repo.settings()
            enc = row.remote_password_enc
            if req.remotePassword:
                enc = encrypt_secret(req.remotePassword, self.settings.auth_secret_key)
            elif req.targetType == "local":
                enc = ""  # 切回本地时清掉远端密码，避免无谓留存
            repo.touch(
                row,
                enabled=req.enabled,
                frequency=req.frequency,
                time_of_day=req.timeOfDay,
                weekday=req.weekday,
                day_of_month=req.dayOfMonth,
                retention=req.retention,
                target_type=req.targetType,
                local_dir=req.localDir or "./backups",
                remote_host=req.remoteHost.strip(),
                remote_port=req.remotePort,
                remote_user=req.remoteUser.strip(),
                remote_password_enc=enc,
                remote_path=req.remotePath.strip(),
                remote_secure=req.remoteSecure,
                include_config=req.includeConfig,
                include_db=req.includeDb,
                db_scope=req.dbScope,
            )
        return self.view()

    @staticmethod
    def _validate(req: BackupSettingsRequest) -> None:
        if not req.includeConfig and not req.includeDb:
            raise ValueError("配置与数据库至少要备份一项")
        if req.targetType != "local" and not req.remoteHost.strip():
            raise ValueError("远端备份必须填写地址")
        if req.targetType == "smb" and not req.remotePath.strip():
            raise ValueError("SMB 必须填写共享名（例如 share 或 share\\backup）")

    def test(self, req: BackupSettingsRequest) -> Dict[str, Any]:
        """测试目标连通性，不保存配置。"""
        with self.database.transaction() as session:
            row = BackupRepository(session).settings()
            target = self.target_from_request(req, row)
        try:
            message = probe(target)
        except TransferError as exc:
            return {"ok": False, "message": str(exc)}
        return {"ok": True, "message": message}

    # ------------------------------------------------------------------ 调度

    def due(self, now: Optional[datetime] = None) -> bool:
        """是否到了该备份的时间。"""
        now = now or datetime.now()
        with self.database.transaction() as session:
            row = BackupRepository(session).settings()
            if not row.enabled:
                return False
            reference = to_local_naive(row.last_run_at or row.updated_at)
            nxt = next_run_at(row, reference)
            return bool(nxt and now >= nxt)

    # ------------------------------------------------------------------ 执行

    def run(self, trigger: str = "manual") -> Dict[str, Any]:
        """执行一次备份（阻塞，调用方负责放到线程里）。

        Args:
            trigger: ``manual`` / ``auto``。

        Returns:
            备份记录字典；失败时 ``status=failed``，不抛异常。
        """
        if not self._run_lock.acquire(blocking=False):
            raise ValueError("已有备份任务正在执行，请稍后再试")
        try:
            return self._run_locked(trigger)
        finally:
            self._run_lock.release()

    def _run_locked(self, trigger: str) -> Dict[str, Any]:
        """``run`` 的实际实现（已持有运行锁）。"""
        with self.database.transaction() as session:
            repo = BackupRepository(session)
            row = repo.settings()
            if not row.include_config and not row.include_db:
                raise ValueError("配置与数据库至少要备份一项")
            target = self.target_from_row(row)
            record = repo.add_record(trigger, row.target_type)
            record_id = record.id

        ok = False
        message = ""
        location = ""
        size = 0
        name = ""
        try:
            with tempfile.TemporaryDirectory(prefix="affin-backup-") as tmp:
                # 远端目标（ftp/tftp/smb 有明文协议）不写密钥：包一旦落到别人机器上，
                # API Key 与数据库密码就跟着走了。本地备份仍保留密钥，靠 0600 权限兜住。
                package = self._build_package(Path(tmp), include_secrets=target.kind == "local")
                name = package.name
                size = package.stat().st_size
                location = upload(target, package, name)
            ok = True
            message = "备份完成"
            if target.kind == "local":
                removed = prune_local(target.local_path(), self._retention(), FILE_PREFIX)
                if removed:
                    message += f"；已清理 {len(removed)} 个旧包"
        except (TransferError, ValueError, OSError) as exc:
            message = str(exc)[:300]
        except Exception as exc:  # noqa: BLE001 - 任何异常都要落记录，不能静默
            logger.exception("备份失败")
            message = f"{exc.__class__.__name__}: {exc}"[:300]

        with self.database.transaction() as session:
            repo = BackupRepository(session)
            record = repo.get_record(record_id)
            if record is not None:
                repo.finish_record(
                    record,
                    status="ok" if ok else "failed",
                    location=location,
                    size_bytes=size,
                    message=message,
                    file_name=name,
                )
            row = repo.settings()
            repo.touch(
                row,
                last_run_at=utcnow(),
                last_status="ok" if ok else "failed",
                last_message=message,
            )
            repo.trim_records()
            return self._record_dict(record) if record else {}

    def _retention(self) -> int:
        with self.database.transaction() as session:
            return BackupRepository(session).settings().retention

    def _build_package(self, folder: Path, include_secrets: bool = True) -> Path:
        """组装备份 zip。

        逐表流式写入：一张表写完就释放，不把整库读进内存
        （``dbScope=all`` 时 ``price_daily`` / ``fund_nav`` 可能几十万行）。

        Args:
            folder: 临时目录。
            include_secrets: 配置段是否包含 API Key / 数据库密码。
                远端目标必须传 False —— 那些协议里有明文的。
        """
        now = datetime.now()
        # 文件名带毫秒 + 2 位随机：同一秒内连续点「立即备份」不会互相覆盖
        suffix = f"{now.microsecond // 1000:03d}{secrets.token_hex(1)}"
        name = f"{FILE_PREFIX}{now:%Y%m%d-%H%M%S}-{suffix}.zip"
        path = folder / name

        counts: Dict[str, int] = {}
        with self.database.transaction() as session:
            row = BackupRepository(session).settings()
            include_config = bool(row.include_config)
            include_db = bool(row.include_db)
            scope = row.db_scope

            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                if include_config:
                    # 配置快照体积很小（账号/权限/厂商/模型），一次性序列化即可
                    zf.writestr("config.json", json.dumps(
                        self.snapshot.export(
                            session, include_secrets=include_secrets, passphrase=""
                        ),
                        ensure_ascii=False, indent=2,
                    ))
                if include_db:
                    for table_name in self._tables_for_scope(scope):
                        counts[table_name] = self._write_table(session, zf, table_name)

                # manifest 最后写：此时 counts 才完整（zip 条目顺序不影响恢复）
                manifest = {
                    "format": PACKAGE_FORMAT,
                    "version": PACKAGE_VERSION,
                    "appVersion": APP_VERSION,
                    "createdAt": now.astimezone().isoformat(timespec="seconds"),
                    "dbKind": self.settings.db_kind,
                    "dbUrl": self.settings.masked_database_url,
                    "includeConfig": include_config,
                    "includeDb": include_db,
                    "dbScope": scope,
                    "counts": counts,
                    "note": (
                        "备份包含 API Key 与数据库密码，请按机密文件保管" if include_secrets
                        else "配置段不含密钥（远端目标），恢复后需重新填写 API Key 与数据库密码"
                    ),
                }
                zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        # 本地目标会用 copy2 保留权限：源文件收紧到 0600，落地那份也就是 0600
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return path

    def _write_table(self, session: Session, zf: zipfile.ZipFile, table_name: str) -> int:
        """把一张表写成 JSON 数组并返回行数（分块迭代，避免大表占满内存）。"""
        model = self._model_for(table_name)
        columns = [c.name for c in model.__table__.columns]
        count = 0
        with zf.open(f"data/{table_name}.json", "w") as fp:
            fp.write(b"[")
            stmt = select(model).execution_options(yield_per=1000)
            for row in session.execute(stmt).scalars():
                item = {name: _json_safe(getattr(row, name)) for name in columns}
                if count:
                    fp.write(b",")
                fp.write(json.dumps(item, ensure_ascii=False).encode("utf-8"))
                count += 1
            fp.write(b"]")
        return count

    def _tables_for_scope(self, scope: str) -> List[str]:
        if scope == "all":
            return list(CONFIG_TABLE_NAMES) + list(BUSINESS_TABLES)
        return list(CONFIG_TABLE_NAMES)

    @staticmethod
    def _model_for(table_name: str):
        """表名 → ORM 模型。"""
        for mapper in Base.registry.mappers:
            cls = mapper.class_
            if getattr(cls, "__tablename__", "") == table_name:
                return cls
        raise KeyError(table_name)

    # ------------------------------------------------------------------ 历史

    def records(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self.database.transaction() as session:
            return [self._record_dict(r) for r in BackupRepository(session).records(limit)]

    @staticmethod
    def _record_dict(row: BackupRecordRow) -> Dict[str, Any]:
        return {
            "id": row.id,
            "createdAt": local_iso(row.created_at) or "",
            "finishedAt": local_iso(row.finished_at) or "",
            "trigger": row.trigger_type,
            "status": row.status,
            "fileName": row.file_name,
            "sizeBytes": row.size_bytes,
            "targetType": row.target_type,
            "location": row.location,
            "message": row.message,
        }

    def download_path(self, record_id: int) -> Path:
        """本地备份包的绝对路径（仅 local 目标可下载）。

        Raises:
            ValueError: 记录不存在、文件不存在、或路径不像是备份包。
        """
        with self.database.transaction() as session:
            record = BackupRepository(session).get_record(record_id)
            if record is None or not record.location:
                raise ValueError("备份记录不存在")
            path = Path(record.location)
        # 只允许下载备份包本身：location 来自数据库，一旦被写脏就变成任意文件读取器
        if path.is_symlink() or not path.is_file():
            raise ValueError("备份文件已不存在（可能被清理或位于远端）")
        if not path.name.startswith(FILE_PREFIX) or path.suffix.lower() != ".zip":
            raise ValueError("该记录指向的不是备份包，已拒绝下载")
        return path

    # ------------------------------------------------------------------ 恢复

    def restore(self, zip_bytes: bytes, scope: str = "config", confirm: str = "") -> Dict[str, Any]:
        """从备份包恢复配置（scope=all 时连业务数据一起）。

        Args:
            zip_bytes: 备份包内容。
            scope: ``config`` 只恢复配置（含账号/权限/厂商/模型）；``all`` 额外恢复业务数据。
            confirm: 必须为 ``RESTORE``，防止误触。

        Returns:
            恢复统计。

        Raises:
            ValueError: 包不合法、确认串不对。
        """
        if confirm != "RESTORE":
            raise ValueError("恢复操作需要确认：请传入 confirm=RESTORE")
        try:
            archive = zipfile.ZipFile(_bytes_reader(zip_bytes))
        except zipfile.BadZipFile as exc:
            raise ValueError("备份包不是有效的 zip 文件") from exc
        with archive as zf:
            names = set(zf.namelist())
            if "manifest.json" not in names:
                raise ValueError("不是本应用的备份包（缺少 manifest.json）")
            # 条目数上限：正常的包是「一张表一个条目」，几百个已经离谱
            if len(names) > 256:
                raise ValueError("备份包条目过多，不是本应用生成的包")
            manifest = json.loads(
                self._read_entry(zf, "manifest.json", _MAX_SMALL_ENTRY).decode("utf-8")
            )
            if manifest.get("format") != PACKAGE_FORMAT:
                raise ValueError("备份包格式不匹配")
            if int(manifest.get("version") or 0) > PACKAGE_VERSION:
                raise ValueError(f"备份包版本 {manifest.get('version')} 高于当前程序，请升级后再恢复")
            result: Dict[str, Any] = {"config": 0, "tables": {}, "warnings": []}
            config_included = "config.json" in names
            if config_included:
                envelope = json.loads(
                    self._read_entry(zf, "config.json", _MAX_SMALL_ENTRY).decode("utf-8")
                )
                with self.database.transaction() as session:
                    stats = self.snapshot.import_config(session, envelope, mode="replace")
                result["config"] = stats.get("envKeys", 0)
                result["tables"].update(stats.get("tables", {}))

            if scope == "all":
                pending: Dict[str, List[Dict[str, Any]]] = {}
                for entry in sorted(names):
                    if not entry.startswith("data/") or not entry.endswith(".json"):
                        continue
                    table_name = entry[5:-5]
                    if table_name not in CONFIG_TABLE_NAMES and table_name not in BUSINESS_TABLES:
                        continue
                    # 已有 config.json 时，配置表已由 import_config 处理（密钥会用本机
                    # AUTH_SECRET_KEY 重新加密）。再用 data/ 里的原样覆盖，会把跨机器
                    # 恢复的 API Key 换成源机密文，直接解不开。
                    if config_included and table_name in CONFIG_TABLE_NAMES:
                        continue
                    pending[table_name] = json.loads(
                        self._read_entry(zf, entry, _MAX_TABLE_ENTRY).decode("utf-8")
                    )
                if pending:
                    # 父表先恢复（如 stocks 先于 daily_metrics），否则外键校验失败；
                    # 整个业务数据段放在一个事务里，任何一张表失败都整体回滚，
                    # 避免逐表提交留下半恢复状态。
                    ordered = _order_tables_by_fk(pending)
                    with self.database.transaction() as session:
                        for table_name in ordered:
                            result["tables"][table_name] = self._restore_table(
                                session, table_name, pending[table_name]
                            )
                    # 序列对齐必须在事务提交后单独执行：失败也只影响后续自增，不回滚数据
                    for table_name in ordered:
                        self._reset_sequence(table_name)
        result["restartRequired"] = True
        return result

    @staticmethod
    def _read_entry(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
        """按实际解压字节数读取条目，超过上限即中止。

        zip 头里的 ``file_size`` 由压缩包自己声明，构造一个「声明 1KB、实际 1GB」
        的包就能绕过按声明值做的检查。这里只认真正读出来的字节数。

        Args:
            zf: 已打开的压缩包。
            name: 条目名。
            limit: 解压后字节上限。

        Returns:
            条目内容。

        Raises:
            ValueError: 超过上限。
        """
        chunks: List[bytes] = []
        total = 0
        with zf.open(name) as fp:
            while True:
                chunk = fp.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise ValueError(
                        f"{name} 解压后超过 {limit // (1024 ** 2)}MB，请直接在服务器上恢复"
                    )
                chunks.append(chunk)
        return b"".join(chunks)

    def _restore_table(
        self, session: Session, table_name: str, rows: List[Dict[str, Any]]
    ) -> Dict[str, int]:
        """整表替换（先清空再插入），保留原 id 以维持关联。

        调用方负责事务边界（``restore`` 把整段业务数据放在同一事务中）。
        """
        model = self._model_for(table_name)
        # 账号表不允许被空文件清空：清掉 users 就等于把自己锁在门外
        if table_name in ("users", "vip_users") and not rows:
            logger.warning("备份包中 %s 为空，跳过整表恢复以保护当前账号", table_name)
            return {"restored": 0, "skipped": "empty"}
        session.execute(delete(model))
        count = 0
        for raw in rows:
            values = {}
            for col in model.__table__.columns:
                if col.name in raw:
                    values[col.name] = _restore_value(col, raw[col.name])
            session.add(model(**values))
            count += 1
        session.flush()
        return {"restored": count}

    def _reset_sequence(self, table_name: str) -> None:
        """PostgreSQL 自增序列手动对齐，否则恢复后新插入会主键冲突。"""
        if self.database.engine.dialect.name != "postgresql":
            return
        if "id" not in {c.name for c in self._model_for(table_name).__table__.columns}:
            return
        try:
            with self.database.engine.begin() as conn:
                conn.execute(text(
                    "SELECT setval(pg_get_serial_sequence(:t, 'id'), "
                    "COALESCE((SELECT MAX(id) FROM " + table_name + "), 1))"
                ), {"t": table_name})
        except Exception:  # noqa: BLE001 - 序列不存在（非自增主键）时跳过
            logger.warning("重置序列失败 table=%s", table_name)


def _order_tables_by_fk(table_names: Iterable[str]) -> List[str]:
    """按外键依赖排序恢复顺序：被引用的父表排在引用它的子表之前。

    同层按表名升序，保证结果稳定；环（理论上不该有）遇到时直接跳过，不无限递归。

    Args:
        table_names: 待恢复表名集合。

    Returns:
        排好序的表名列表。
    """
    wanted = set(table_names)
    parents: Dict[str, List[str]] = {}
    for name in wanted:
        refs = set()
        for fk in BackupService._model_for(name).__table__.foreign_keys:
            target = fk.column.table.name
            if target in wanted and target != name:
                refs.add(target)
        parents[name] = sorted(refs)

    ordered: List[str] = []
    done: Set[str] = set()
    visiting: Set[str] = set()

    def visit(name: str) -> None:
        if name in done or name in visiting:
            return
        visiting.add(name)
        for parent in parents.get(name, ()):
            visit(parent)
        visiting.discard(name)
        done.add(name)
        ordered.append(name)

    for name in sorted(wanted):
        visit(name)
    return ordered


def _restore_value(column, value: Any) -> Any:
    """恢复时按列类型还原，复用快照模块的转换规则。"""
    from app.service.config_snapshot import _dejsonify

    return _dejsonify(column, value)


def _bytes_reader(data: bytes):
    """把字节包成 zipfile 可读的流。"""
    import io

    return io.BytesIO(data)
