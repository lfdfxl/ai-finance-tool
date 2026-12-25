"""023 紧凑化迁移：旧结构 → 新结构的转换结果、过滤规则与磁盘回收。"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from migrations.migrate import _apply, _iter_migration_files, _reclaim_sqlite_space, run_migrations

MIGRATION_023 = "023_stock_valuation_compact"


def _apply_before_023(engine) -> None:
    for path in _iter_migration_files():
        if path.stem < MIGRATION_023:
            _apply(engine, path)


def _apply_023(engine) -> None:
    path = next(p for p in _iter_migration_files() if p.stem == MIGRATION_023)
    _apply(engine, path)


def test_legacy_rows_are_compacted_converted_and_filtered(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'legacy.db').as_posix()}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE schema_migrations ("
                "version VARCHAR(64) PRIMARY KEY, "
                "applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
        )
    _apply_before_023(engine)

    today = date.today()
    recent = today.isoformat()
    old = (today - timedelta(days=2200)).isoformat()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sector_catalog (code, name, sort_order, sw_boards) "
                "VALUES ('881155', '银行', 0, '银行')"
            )
        )
        legacy = [
            ("600000", recent, "银行", "浦发银行", "12.345678", "0.503800", "4133238759558.61"),
            ("000001", recent, "银行", "平安银行", "-1.475940", "-2303.026982", "24060780.0"),
            ("300750", recent, "饲料", "未认领板块", "10", "1", "100"),
            ("600001", old, "银行", "窗口外", "10", "1", "100"),
            ("600002", recent, None, "无板块", "10", "1", "100"),
        ]
        conn.execute(
            text(
                "INSERT INTO stock_valuation_daily "
                "(code, trade_date, board_name, stock_name, pe_ttm, pb_mrq, total_mv) "
                "VALUES (:c, :d, :b, :n, :pe, :pb, :mv)"
            ),
            [
                {"c": c, "d": d, "b": b, "n": n, "pe": pe, "pb": pb, "mv": mv}
                for c, d, b, n, pe, pb, mv in legacy
            ],
        )

    _apply_023(engine)

    cols = {c["name"] for c in inspect(engine).get_columns("stock_valuation_daily")}
    assert cols == {"code", "trade_date", "board_id", "pe_ttm", "pb_mrq", "total_mv"}
    indexes = {i["name"] for i in inspect(engine).get_indexes("stock_valuation_daily")}
    assert indexes == {"ix_stock_valuation_board_date", "ix_stock_valuation_date"}

    with engine.connect() as conn:
        ddl = conn.execute(
            text("SELECT sql FROM sqlite_master WHERE type='table' AND name='stock_valuation_daily'")
        ).scalar()
        assert "WITHOUT ROWID" in ddl.upper()
        rows = conn.execute(
            text(
                "SELECT s.code, b.name, s.pe_ttm, s.pb_mrq, s.total_mv "
                "FROM stock_valuation_daily s JOIN sector_board b ON b.id = s.board_id "
                "ORDER BY s.code"
            )
        ).all()
    assert rows == [
        ("000001", "银行", -1475940, -2303026982, 2406078000),
        ("600000", "银行", 12345678, 503800, 413323875955861),
    ]
    engine.dispose()


def test_fresh_migrations_match_orm_schema(tmp_path: Path) -> None:
    """新建库跑完全量迁移后，列与索引必须和 ORM 模型一致（防两套结构漂移）。"""
    from app.domain.models import StockValuationDailyRow

    url = f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}"
    run_migrations(url)
    engine = create_engine(url)
    try:
        db_cols = {c["name"] for c in inspect(engine).get_columns("stock_valuation_daily")}
        model_cols = {c.name for c in StockValuationDailyRow.__table__.columns}
        assert db_cols == model_cols
        db_idx = {i["name"] for i in inspect(engine).get_indexes("stock_valuation_daily")}
        model_idx = {i.name for i in StockValuationDailyRow.__table__.indexes}
        assert db_idx == model_idx
        board_cols = {c["name"] for c in inspect(engine).get_columns("sector_board")}
        assert board_cols == {"id", "name"}
    finally:
        engine.dispose()


def test_reclaim_sqlite_space_shrinks_file(tmp_path: Path) -> None:
    """大量删除产生空闲页后，VACUUM 应能回收物理空间。"""
    db_file = tmp_path / "bloat.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE junk (id INTEGER PRIMARY KEY, body TEXT)"))
        conn.execute(
            text("INSERT INTO junk (body) VALUES (:b)"),
            [{"b": "x" * 1000} for _ in range(6000)],
        )
        conn.execute(text("DELETE FROM junk"))
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        before_pages = conn.execute(text("PRAGMA page_count")).scalar()
        before_free = conn.execute(text("PRAGMA freelist_count")).scalar()
    assert before_free >= 1024

    _reclaim_sqlite_space(engine)

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        after_pages = conn.execute(text("PRAGMA page_count")).scalar()
        after_free = conn.execute(text("PRAGMA freelist_count")).scalar()
    engine.dispose()
    assert after_pages < before_pages
    assert after_free == 0
