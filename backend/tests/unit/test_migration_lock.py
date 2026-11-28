"""迁移并发：public/admin 同时启动时，空库上只能有一个进程真正建表。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from migrations.migrate import _iter_migration_files

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def test_two_processes_migrate_fresh_sqlite_in_parallel(tmp_path: Path) -> None:
    """两个进程同时跑迁移：都要成功，且迁移脚本只被应用一次。"""
    db_file = tmp_path / "race.db"
    url = f"sqlite:///{db_file.as_posix()}"
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from migrations.migrate import run_migrations;"
        "print(run_migrations(sys.argv[2]))"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(BACKEND_ROOT), url],
            cwd=str(BACKEND_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for _ in range(2)
    ]
    results = [proc.communicate(timeout=180) for proc in procs]

    for proc, (out, err) in zip(procs, results):
        assert proc.returncode == 0, f"迁移进程失败：{err[-800:]}"

    counts = []
    for out, _err in results:
        lines = [line for line in out.strip().splitlines() if line.strip().isdigit()]
        assert lines, out
        counts.append(int(lines[-1]))

    total = len(_iter_migration_files())
    assert sum(counts) == total, f"两次进程共应用 {counts} 个脚本，应为 {total}"

    engine = create_engine(url)
    with engine.connect() as conn:
        applied = conn.execute(text("SELECT COUNT(*) FROM schema_migrations")).scalar()
    engine.dispose()
    assert applied == total
