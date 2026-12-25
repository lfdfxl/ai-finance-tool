"""024 清理孤立板块维度行：只删未被 stock_valuation_daily 引用的行。"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import create_engine, text

from migrations.migrate import _apply, _iter_migration_files, run_migrations

MIGRATION_024 = "024_cleanup_orphan_sector_board"


def test_024_removes_only_unreferenced_boards(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'orphan.db').as_posix()}"
    run_migrations(url)
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            versions = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
            assert MIGRATION_024 in versions
            conn.execute(text("INSERT INTO sector_board (id, name) VALUES (1, '银行'), (2, '饲料'), (3, '饰品')"))
            conn.execute(text(
                "INSERT INTO stock_valuation_daily "
                "(code, trade_date, board_id, pe_ttm, pb_mrq, total_mv) "
                "VALUES ('600000', '2026-12-25', 1, 1000000, 503800, 100000000)"
            ))
        path = next(p for p in _iter_migration_files() if p.stem == MIGRATION_024)
        _apply(engine, path)
        with engine.connect() as conn:
            names = [r[0] for r in conn.execute(text("SELECT name FROM sector_board ORDER BY id"))]
            rows = conn.execute(text("SELECT COUNT(*) FROM stock_valuation_daily")).scalar()
        assert names == ["银行"]
        assert rows == 1
    finally:
        engine.dispose()
