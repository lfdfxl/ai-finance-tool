"""备份配置与历史仓储。

约定:
    - ``backup_settings`` 恒为单行（id=1），取不到时按默认值补一行；
    - 查询全部参数化，不拼字符串；
    - 密码以密文存储，本层不做加解密（由 service 负责）。
"""

from __future__ import annotations

from typing import List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.models import BackupRecordRow, BackupSettingRow, utcnow

SETTINGS_ID = 1


class BackupRepository:
    """自动备份配置 + 执行历史。"""

    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------ 配置

    def settings(self) -> BackupSettingRow:
        """读取配置行；不存在时创建默认行（不提交，由调用方决定）。"""
        row = self.session.get(BackupSettingRow, SETTINGS_ID)
        if row is None:
            row = BackupSettingRow(id=SETTINGS_ID, updated_at=utcnow())
            self.session.add(row)
            self.session.flush()
        return row

    def touch(self, row: BackupSettingRow, **fields) -> BackupSettingRow:
        """批量更新字段并刷新 updated_at。"""
        for key, value in fields.items():
            setattr(row, key, value)
        row.updated_at = utcnow()
        self.session.flush()
        return row

    # ------------------------------------------------------------------ 记录

    def add_record(
        self,
        trigger_type: str,
        target_type: str,
        file_name: str = "",
        status: str = "running",
        message: str = "",
    ) -> BackupRecordRow:
        row = BackupRecordRow(
            created_at=utcnow(),
            trigger_type=trigger_type,
            target_type=target_type,
            file_name=file_name,
            status=status,
            message=message,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def finish_record(
        self,
        row: BackupRecordRow,
        status: str,
        location: str = "",
        size_bytes: int = 0,
        message: str = "",
        file_name: str = "",
    ) -> BackupRecordRow:
        row.status = status
        row.location = location
        if file_name:
            row.file_name = file_name
        row.size_bytes = size_bytes
        row.message = message[:500]
        row.finished_at = utcnow()
        self.session.flush()
        return row

    def records(self, limit: int = 20) -> List[BackupRecordRow]:
        return list(
            self.session.execute(
                select(BackupRecordRow)
                .order_by(BackupRecordRow.id.desc())
                .limit(max(1, min(limit, 200)))
            ).scalars().all()
        )

    def get_record(self, record_id: int) -> Optional[BackupRecordRow]:
        return self.session.get(BackupRecordRow, record_id)

    def trim_records(self, keep: int = 200) -> None:
        """只保留最近 N 条历史，避免表无限增长。"""
        ids = list(
            self.session.execute(
                select(BackupRecordRow.id)
                .order_by(BackupRecordRow.id.desc())
                .offset(keep)
            ).scalars().all()
        )
        if ids:
            self.session.execute(delete(BackupRecordRow).where(BackupRecordRow.id.in_(ids)))
            self.session.flush()
