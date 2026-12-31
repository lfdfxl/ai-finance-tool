"""板块模块：映射归组、估值聚合口径、表清单同步。

对应需求「大盘数据增加板块信息」与「新增模块同步管理员的模块管理、
用户权限管理、数据表库生成维护以及备份功能」——模块新增/调整时，
表清单与备份清单必须一起改；本文件把这条约束固化成断言。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import inspect

import pytest

from app.datasource.sector import StockValuationPoint
from app.domain.models import ALL_TABLES, SectorCatalogRow, StockValuationDailyRow
from app.domain.sector_boards import (
    normalize_board_name,
    resolve_boards,
    target_boards,
    unmapped_boards,
)
from app.service.backup_service import (
    BACKUP_EXCLUDED_TABLES,
    BUSINESS_TABLES,
    CONFIG_TABLE_NAMES,
    REBUILDABLE_TABLES,
)
from app.service.market_service import required_last_trading_day
from app.service.sector_service import SectorService


class TestBoardMapping:
    """同花顺行业名 → 申万二级板块名的归组规则。"""

    def test_normalize_strips_level_suffix(self) -> None:
        """Ⅱ/Ⅲ 后缀要剥掉，否则和同花顺的名字永远对不上。"""
        assert normalize_board_name("IT服务Ⅱ") == "IT服务"
        assert normalize_board_name("白酒Ⅲ") == "白酒"
        assert normalize_board_name("半导体") == "半导体"

    def test_same_name_matches_with_suffix(self) -> None:
        """同名行业直接命中，包括东财侧带 Ⅱ 后缀的情况。"""
        available = ["半导体", "IT服务Ⅱ", "白酒Ⅱ", "中药Ⅱ"]
        assert resolve_boards("半导体", available) == ("半导体",)
        assert resolve_boards("IT服务", available) == ("IT服务Ⅱ",)

    def test_alias_maps_merged_industry(self) -> None:
        """同花顺把若干申万二级合并成一个行业时，按别名取并集。"""
        available = ["乘用车", "商用车", "航空装备Ⅱ", "航天装备Ⅱ", "航海装备Ⅱ", "地面兵装Ⅱ"]
        assert resolve_boards("汽车整车", available) == ("乘用车", "商用车")
        assert set(resolve_boards("军工装备", available)) == {
            "航空装备Ⅱ",
            "航天装备Ⅱ",
            "航海装备Ⅱ",
            "地面兵装Ⅱ",
        }

    def test_unknown_industry_returns_empty(self) -> None:
        """映射不到就返回空 —— 宁可估值留空，也不借邻块数据。"""
        assert resolve_boards("不存在的行业", ["半导体"]) == ()

    def test_prefers_level_two_when_duplicated(self) -> None:
        """同名多层级同时出现时只留二级，避免同一批股票被算两遍。"""
        assert resolve_boards("中药", ["中药Ⅱ", "中药Ⅲ"]) == ("中药Ⅱ",)

    def test_every_alias_target_is_a_plain_name(self) -> None:
        """别名表里不能写死层级后缀，否则换成 Ⅲ 级就失配。"""
        for name in ("汽车整车", "军工装备", "文化传媒", "种植业与林业"):
            for target in target_boards(name):
                assert not target.endswith(("Ⅱ", "Ⅲ"))

    def test_unmapped_boards_is_reported(self) -> None:
        """没被任何行业认领的板块要能反查出来（用于自检映射是否遗漏）。"""
        available = ["半导体", "饲料"]
        assert unmapped_boards(available, ["半导体"]) == ("饲料",)


class TestTableSync:
    """新增表必须同步备份清单与排除清单。"""

    def test_all_tables_covered_by_backup_lists(self) -> None:
        """每张有模型表的生成物，都要么进备份、要么显式说明为何不进。"""
        names = {cls.__tablename__ for cls in ALL_TABLES}
        covered = set(CONFIG_TABLE_NAMES) | set(BUSINESS_TABLES)
        covered |= set(BACKUP_EXCLUDED_TABLES) | set(REBUILDABLE_TABLES)
        assert names - covered == set(), (
            "以下表既不在备份清单也没有排除说明：" + ", ".join(sorted(names - covered))
        )

    def test_rebuildable_tables_are_not_in_business_backup(self) -> None:
        """可再生的大表不能同时又进备份，否则备份体积失控。"""
        assert set(REBUILDABLE_TABLES) & set(BUSINESS_TABLES) == set()

    def test_sector_tables_registered(self) -> None:
        """板块相关表必须出现在备份或再生清单里。"""
        names = set(BUSINESS_TABLES) | set(REBUILDABLE_TABLES)
        assert {"sector_board", "sector_catalog", "sector_valuation_daily"} <= names
        assert "stock_valuation_daily" in set(REBUILDABLE_TABLES)
        # 板块维度表由底座自动重建，不能进整表备份（否则恢复时触发外键冲突）
        assert "sector_board" in set(REBUILDABLE_TABLES)
        assert "sector_board" not in set(BUSINESS_TABLES)


class TestValuationAggregate:
    """板块估值聚合口径：平均只取正值，加权走整体法。"""

    @staticmethod
    def _point(code: str, pe: str | None, pb: str | None, mv: str, day: str = "2026-01-05"):
        return StockValuationDailyRow(
            code=code,
            trade_date=day,
            pe_ttm=None if pe is None else Decimal(pe),
            pb_mrq=None if pb is None else Decimal(pb),
            total_mv=Decimal(mv),
        )

    def _fake_repo(self, rows):
        """构造一个只返回给定行的假仓储（避免起数据库）。"""
        captured: dict = {}

        class _FakeRepo:
            def load_points(self, boards, start, end):
                captured["boards"] = tuple(boards)
                return rows

        return SectorService(provider=None), _FakeRepo(), captured  # type: ignore[arg-type]

    def test_average_skips_non_positive(self) -> None:
        """亏损股（PE<0）不参与平均，也不进整体法的分母。"""
        rows = [
            self._point("A", "10", "2", "100"),
            self._point("B", "30", "4", "300"),
            self._point("C", "-5", "-1", "200"),
        ]
        service, repo, captured = self._fake_repo(rows)
        out = service._aggregate(repo, ["半导体"], date(2026, 1, 1), date(2026, 1, 31))
        assert captured["boards"] == ("半导体",)
        assert len(out) == 1
        assert out[0]["avg_pe"] == Decimal("20")
        assert out[0]["avg_pb"] == Decimal("3")
        # 整体法：Σ市值 / Σ(市值/PE) = 400 / (100/10 + 300/30) = 400/20 = 20
        assert out[0]["weighted_pe"] == Decimal("20")
        # 整体法 PB：400 / (100/2 + 300/4) = 400/125 = 3.2
        assert out[0]["weighted_pb"] == Decimal("3.2")
        assert out[0]["sample_size"] == 3

    def test_weighted_differs_from_average(self) -> None:
        """加权必须体现市值权重，否则和简单平均没有区别。"""
        rows = [
            self._point("BIG", "10", "2", "900"),
            self._point("SMALL", "100", "10", "100"),
        ]
        service, repo, _ = self._fake_repo(rows)
        out = service._aggregate(repo, ["半导体"], date(2026, 1, 1), date(2026, 1, 31))
        assert out[0]["avg_pe"] == Decimal("55")
        # 整体法：1000 / (900/10 + 100/100) = 1000/91 ≈ 10.99，被大市值股拉低
        assert out[0]["weighted_pe"] == Decimal("1000") / Decimal("91")
        assert out[0]["weighted_pe"] < out[0]["avg_pe"]

    def test_all_negative_yields_none(self) -> None:
        """整块亏损时不硬算一个负数 PE 出来。"""
        rows = [self._point("A", "-10", "-2", "100"), self._point("B", "-30", "-4", "300")]
        service, repo, _ = self._fake_repo(rows)
        out = service._aggregate(repo, ["半导体"], date(2026, 1, 1), date(2026, 1, 31))
        assert out[0]["avg_pe"] is None
        assert out[0]["weighted_pe"] is None

    def test_points_grouped_by_trade_date(self) -> None:
        """不同交易日必须分别聚合，不能混成一个截面。"""
        rows = [
            self._point("A", "10", "2", "100", day="2026-01-05"),
            self._point("B", "20", "4", "100", day="2026-01-06"),
        ]
        service, repo, _ = self._fake_repo(rows)
        out = service._aggregate(repo, ["半导体"], date(2026, 1, 1), date(2026, 1, 31))
        assert [item["trade_date"] for item in out] == ["2026-01-05", "2026-01-06"]
        assert out[0]["sample_size"] == 1


class TestBackfillCompleteness:
    """底座回填必须按完整交易日落库（回归：页边界把一天切成两半）。"""

    @staticmethod
    def _point(code: str, day: str) -> StockValuationPoint:
        return StockValuationPoint(
            code=code,
            trade_date=day,
            board_name="半导体",
            stock_name=code,
            pe_ttm=Decimal("20"),
            pb_mrq=Decimal("3"),
            total_mv=Decimal("100"),
        )

    def test_day_split_by_page_boundary_is_written_once_and_complete(self, monkeypatch):
        """一天横跨两页时，只能写一次且包含两页的全部行。

        东财一页 1 万行约合 2.2 个交易日，页边界必然切开某个交易日；
        旧实现按页整日替换，后一页会把前一页刚写的行删掉，
        落库结果只有半天成分股（实测 2026-11-26 只剩 128/188 行），
        据此算出的加权 PE/PB 全错。
        """
        from app.service import sector_service as module

        written: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def valuation_coverage(self):
                return None, None

            def replace_day(self, day, rows):
                written.append((day, len(rows)))
                return len(rows)

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        # 两页：第 1 页结束在 01-06 中间，第 2 页继续 01-06
        pages = [
            [self._point("A", "2026-01-05"), self._point("B", "2026-01-05"), self._point("A", "2026-01-06")],
            [self._point("B", "2026-01-06"), self._point("C", "2026-01-06"), self._point("A", "2026-01-07")],
        ]

        class Provider:
            def fetch_valuation(self, start, end, on_page=None):
                for page in pages:
                    on_page(page)

        service = SectorService(Provider())  # type: ignore[arg-type]
        service._backfill_once(_Session())  # type: ignore[arg-type]

        assert written == [
            ("2026-01-05", 2),
            ("2026-01-06", 3),
            ("2026-01-07", 1),
        ]

    def test_extends_history_after_tail_is_current(self, monkeypatch):
        """末端补齐后要按年向前补历史，不能让 3/5 年 PE/PB 只剩最近一年。

        回归：底座起点被写死成 SECTOR_DEFAULT_DAYS（约 402 天），
        2026-11-30 看 5 年时估值线从 2025-10 才开始，指数线却是全程。
        """
        from app.service import sector_service as module

        today = date.today()
        required = required_last_trading_day(today, datetime.now()).isoformat()
        base_first = "2025-10-24"
        ranges: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def valuation_coverage(self):
                return base_first, required

            def calendar_dates(self, _start, _end):
                return []

            def existing_dates(self, _start, _end):
                return set()

            def replace_day(self, day, rows):
                return len(rows)

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        class Provider:
            def fetch_valuation(self, start, end, on_page=None):
                ranges.append((start, end))
                on_page([
                    StockValuationPoint(
                        code="A",
                        trade_date=end.isoformat(),
                        board_name="银行",
                        stock_name="A",
                        pe_ttm=Decimal("5"),
                        pb_mrq=Decimal("0.5"),
                        total_mv=Decimal("100"),
                    )
                ])

        service = SectorService(Provider())  # type: ignore[arg-type]
        written = service._backfill_once(_Session())  # type: ignore[arg-type]
        assert len(written) == 1
        assert written == [ranges[0][1].isoformat()]

        start, end = ranges[0]
        assert end == date.fromisoformat(base_first) - timedelta(days=1)
        # 每轮只前进约一年，起点取「目标 5 年起点」与「分块起点」中较晚者
        expected_start = max(
            today - timedelta(days=module._calendar_span(module._HISTORY_TARGET_DAYS)),
            end - timedelta(days=module._calendar_span(module._BACKFILL_CHUNK_DAYS)),
        )
        assert start == expected_start

    def test_stale_tail_is_fetched_in_chunks(self, monkeypatch):
        """本地底座落后多年时也要按段推进，不能一次拉满 5 年。"""
        from app.service import sector_service as module

        today = date.today()
        ranges: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def valuation_coverage(self):
                return "2021-01-01", "2021-01-01"

            def replace_day(self, day, rows):
                return len(rows)

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        class Provider:
            def fetch_valuation(self, start, end, on_page=None):
                ranges.append((start, end))
                on_page([
                    StockValuationPoint(
                        code="A",
                        trade_date=end.isoformat(),
                        board_name="银行",
                        stock_name="A",
                        pe_ttm=Decimal("5"),
                        pb_mrq=Decimal("0.5"),
                        total_mv=Decimal("100"),
                    )
                ])

        service = SectorService(Provider())  # type: ignore[arg-type]
        service._backfill_once(_Session())  # type: ignore[arg-type]

        start, end = ranges[0]
        assert end < today
        assert end == start + timedelta(days=module._calendar_span(module._BACKFILL_CHUNK_DAYS))

    def test_internal_hole_is_repaired_even_when_tail_and_history_complete(self, monkeypatch):
        """首尾都在但中段缺交易日时必须补洞，不能永远只补末端/更早历史。

        回归：按页回填中途中断留下 2024-03-04~2024-09-30 的空洞，
        ``_backfill_once`` 只看 base_first/base_last 导致洞永久存在。
        """
        from app.service import sector_service as module

        today = date.today()
        required = required_last_trading_day(today, datetime.now()).isoformat()
        calendar = [
            "2024-02-29", "2024-03-01", "2024-03-04", "2024-03-05",
            "2024-03-06", "2024-03-07", "2024-10-08",
        ]
        existing = {"2024-02-29", "2024-03-01", "2024-10-08"}
        ranges: list = []
        written: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def valuation_coverage(self):
                return "2021-08-23", required

            def calendar_dates(self, _start, _end):
                return list(calendar)

            def existing_dates(self, _start, _end):
                return set(existing)

            def replace_day(self, day, rows):
                written.append(day)
                return len(rows)

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        class Provider:
            def fetch_valuation(self, start, end, on_page=None):
                ranges.append((start, end))
                for day in ("2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07"):
                    if start.isoformat() <= day <= end.isoformat():
                        on_page([
                            StockValuationPoint(
                                code="A",
                                trade_date=day,
                                board_name="半导体",
                                stock_name="A",
                                pe_ttm=Decimal("20"),
                                pb_mrq=Decimal("3"),
                                total_mv=Decimal("100"),
                            )
                        ])

        service = SectorService(Provider())  # type: ignore[arg-type]
        dirty = service._backfill_once(_Session())  # type: ignore[arg-type]

        assert ranges == [(date(2024, 3, 4), date(2024, 3, 7))]
        assert dirty == ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07"]
        assert written == ["2024-03-04", "2024-03-05", "2024-03-06", "2024-03-07"]

    def test_no_internal_hole_returns_empty_without_fetch(self, monkeypatch):
        """首尾与中间交易日都齐时不回源，也不误报。"""
        from app.service import sector_service as module

        today = date.today()
        required = required_last_trading_day(today, datetime.now()).isoformat()
        calendar = ["2024-03-01", "2024-03-04", "2024-03-05"]
        ranges: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def valuation_coverage(self):
                return "2021-08-23", required

            def calendar_dates(self, _start, _end):
                return list(calendar)

            def existing_dates(self, _start, _end):
                return set(calendar)

            def replace_day(self, day, rows):
                raise AssertionError("没有缺口时不该写库")

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        class Provider:
            def fetch_valuation(self, start, end, on_page=None):
                ranges.append((start, end))

        service = SectorService(Provider())  # type: ignore[arg-type]
        assert service._backfill_once(_Session()) == []  # type: ignore[arg-type]
        assert ranges == []

    def test_long_range_warns_and_kicks_history_backfill(self, monkeypatch):
        """请求区间早于底座起点时必须明说，并安排补数，不能静默截断。"""
        from types import SimpleNamespace

        from app.service import sector_service as module

        required = required_last_trading_day(date.today(), datetime.now()).isoformat()
        warnings: list = []
        kicks: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def load_valuation_range(self, *_args):
                return []

            def board_names(self):
                return []

            def valuation_coverage(self):
                return "2025-10-24", required

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        service = SectorService(object())  # type: ignore[arg-type]
        monkeypatch.setattr(service, "_kick_backfill", lambda: kicks.append(1))
        service._sync_valuation(
            _Session(),  # type: ignore[arg-type]
            SimpleNamespace(code="881155", name="银行"),
            date(2021, 9, 1),
            date.today(),
            warnings,
            boards_all=[],
        )

        assert kicks == [1]
        assert any("2025-10-24" in w for w in warnings)


class TestIncrementalWarm:
    """预热只补缺的段，覆盖标记取并集 —— 否则每天都要重算 5 年。"""

    @staticmethod
    def _row(start: str | None, end: str | None):
        from types import SimpleNamespace

        return SimpleNamespace(code="881155", name="银行", valuation_start=start, valuation_end=end)

    def test_never_computed_returns_full_range(self) -> None:
        """从没算过就整段算，不要退化成「只算最近一年」。"""
        gaps = SectorService._valuation_gaps(
            self._row(None, None), date(2021, 12, 1), date(2026, 12, 1)
        )
        assert gaps == [(date(2021, 12, 1), date(2026, 12, 1))]

    def test_history_and_tail_are_two_separate_gaps(self) -> None:
        """已覆盖中间一段时，只补前面的历史段和后面的增量段。"""
        gaps = SectorService._valuation_gaps(
            self._row("2025-10-24", "2026-11-28"), date(2021, 12, 1), date(2026, 12, 1)
        )
        assert gaps == [
            (date(2021, 12, 1), date(2025, 10, 23)),
            (date(2026, 11, 29), date(2026, 12, 1)),
        ]

    def test_fully_covered_returns_nothing(self) -> None:
        gaps = SectorService._valuation_gaps(
            self._row("2021-01-01", "2026-12-31"), date(2021, 12, 1), date(2026, 12, 1)
        )
        assert gaps == []

    def test_merge_days_bridges_weekend(self) -> None:
        """周五与下周一应当并成一段，不必为它拆两次聚合查询。"""
        from app.service.sector_service import _merge_days

        assert _merge_days(["2026-11-27", "2026-11-30"]) == [
            (date(2026, 11, 27), date(2026, 11, 30))
        ]

    def test_merge_days_splits_distant_days(self) -> None:
        from app.service.sector_service import _merge_days

        assert _merge_days(["2026-01-05", "2026-03-10"]) == [
            (date(2026, 1, 5), date(2026, 1, 5)),
            (date(2026, 3, 10), date(2026, 3, 10)),
        ]

    def test_merge_segments_dedups_overlap(self) -> None:
        """历史段与「底座刚写入的日期」重叠时不能算两遍。"""
        from app.service.sector_service import _merge_segments

        merged = _merge_segments(
            [(date(2026, 1, 1), date(2026, 6, 1)), (date(2026, 3, 1), date(2026, 12, 1))]
        )
        assert merged == [(date(2026, 1, 1), date(2026, 12, 1))]

    def test_mark_valuation_unions_coverage(self) -> None:
        """增量补算尾部不能让 valuation_start 后退（回归：历史被标成没算）。"""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from app.domain.models import SectorCatalogRow
        from app.repository.sector_repo import SectorRepository

        engine = create_engine("sqlite://")
        SectorCatalogRow.__table__.create(engine)
        with Session(engine) as session:
            session.add(
                SectorCatalogRow(code="881155", name="银行", sort_order=0, sw_boards="银行")
            )
            session.flush()
            repo = SectorRepository(session)
            repo.mark_valuation("881155", date(2021, 1, 4), date(2026, 11, 28), 40)
            repo.mark_valuation("881155", date(2026, 11, 29), date(2026, 12, 1), 42)
            session.commit()

            row = repo.get_catalog("881155")
            assert row is not None
            assert row.valuation_start == "2021-01-04"
            assert row.valuation_end == "2026-12-01"
            assert row.valuation_sample_size == 42


class TestRequestBudget:
    """请求路径只补小缺口，大缺口交给后台，不能把 worker 占死。"""

    def test_large_gap_is_deferred_to_backfill(self, monkeypatch) -> None:
        from types import SimpleNamespace

        from app.service import sector_service as module

        warnings: list = []
        kicks: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def load_valuation_range(self, *_args):
                return []

            def board_names(self):
                return ["银行"]

            def valuation_coverage(self):
                return "2021-09-01", "2026-11-28"

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        expected = [
            (date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(200)
        ]

        service = SectorService(object())  # type: ignore[arg-type]
        monkeypatch.setattr(service, "_kick_backfill", lambda: kicks.append(1))
        _, wrote = service._sync_valuation(
            _Session(),  # type: ignore[arg-type]
            SimpleNamespace(code="881155", name="银行"),
            date(2026, 1, 1),
            date(2026, 11, 28),
            warnings,
            boards_all=["银行"],
            expected_dates=expected,
        )

        assert wrote is False
        assert kicks == [1]
        assert any("待后台补齐" in w for w in warnings)

    def test_small_gap_is_computed_inline(self, monkeypatch) -> None:
        """日常只缺一两天时必须当场算，不该让用户等后台。"""
        from types import SimpleNamespace

        from app.service import sector_service as module

        warnings: list = []

        class FakeRepo:
            def __init__(self, _session):
                pass

            def load_valuation_range(self, *_args):
                return []

            def board_names(self):
                return ["银行"]

            def valuation_coverage(self):
                return "2021-09-01", "2026-11-28"

            def load_points(self, *_args):
                return [
                    StockValuationDailyRow(
                        code="A",
                        trade_date="2026-11-28",
                        pe_ttm=Decimal("5"),
                        pb_mrq=Decimal("0.5"),
                        total_mv=Decimal("100"),
                    )
                ]

            def clear_valuation_range(self, *_args):
                return 0

            def upsert_valuation(self, *_args):
                return 1

            def mark_valuation(self, *_args):
                return None

        monkeypatch.setattr(module, "SectorRepository", FakeRepo)

        class _Session:
            def commit(self):
                pass

        service = SectorService(object())  # type: ignore[arg-type]
        monkeypatch.setattr(service, "_kick_backfill", lambda: None)
        merged, wrote = service._sync_valuation(
            _Session(),  # type: ignore[arg-type]
            SimpleNamespace(code="881155", name="银行"),
            date(2026, 11, 1),
            date(2026, 11, 28),
            warnings,
            boards_all=["银行"],
            expected_dates=["2026-11-28"],
        )

        assert wrote is True
        assert merged == {}


class TestBackfillLock:
    """别人持锁时早退，不能把对方的锁删掉。"""

    def test_early_exit_keeps_other_lock(self, monkeypatch) -> None:
        from contextlib import contextmanager

        from app.db import session as db_session
        from app.service import sector_service as module

        deleted: list = []
        disposed: list = []
        started: list = []

        class FakeCache:
            def __init__(self, _session):
                pass

            def get(self, _key, _ttl):
                return {"pid": 999}

            def put(self, *_args):
                raise AssertionError("读到别人的锁时不该覆盖")

            def delete(self, key):
                deleted.append(key)

        class FakeSession:
            def commit(self):
                pass

        class FakeDB:
            def __init__(self, _settings):
                pass

            @contextmanager
            def session(self):
                yield FakeSession()

            def dispose(self):
                disposed.append(1)

        monkeypatch.setattr(module, "MarketCacheRepository", FakeCache)
        monkeypatch.setattr(db_session, "Database", FakeDB)
        monkeypatch.setattr(
            SectorService, "_backfill_once", lambda self, session: started.append(1) or []
        )

        SectorService(object())._run_backfill()  # type: ignore[arg-type]

        assert started == [], "别人持锁时不该开始回填"
        assert deleted == [], "早退分支不能释放别人的锁"
        assert disposed == [1], "无论是否持锁都要释放引擎"


class TestWarmIncrementalRun:
    """预热是增量推进：首次全段，之后只补新增段，不会每天重算 5 年。"""

    @staticmethod
    def _engine():
        from sqlalchemy import create_engine

        from app.domain.models import (
            MarketCache,
            SectorBoardRow,
            SectorCatalogRow,
            SectorValuationDailyRow,
            StockValuationDailyRow,
        )

        engine = create_engine("sqlite://")
        tables = [
            SectorBoardRow.__table__,
            SectorCatalogRow.__table__,
            StockValuationDailyRow.__table__,
            SectorValuationDailyRow.__table__,
            MarketCache.__table__,
        ]
        for table in tables:
            table.create(engine)
        return engine

    @staticmethod
    def _seed(session, days: list) -> None:
        """给「银行」板块铺两只股票在给定交易日的估值。"""
        from sqlalchemy import select

        from app.domain.models import SectorBoardRow, StockValuationDailyRow

        board = session.execute(
            select(SectorBoardRow).where(SectorBoardRow.name == "银行")
        ).scalar_one_or_none()
        if board is None:
            board = SectorBoardRow(name="银行")
            session.add(board)
            session.flush()
        for day in days:
            for code, pe in (("A", "5"), ("B", "15")):
                session.add(
                    StockValuationDailyRow(
                        code=code,
                        trade_date=day,
                        board_id=board.id,
                        pe_ttm=Decimal(pe),
                        pb_mrq=Decimal("0.5"),
                        total_mv=Decimal("100"),
                    )
                )
        session.flush()

    def test_first_run_fills_then_second_run_is_noop(self) -> None:
        from sqlalchemy.orm import Session

        from app.domain.models import SectorCatalogRow, SectorValuationDailyRow
        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        days = ["2026-01-05", "2026-01-06", "2026-01-07"]
        with Session(engine) as session:
            session.add(SectorCatalogRow(code="881155", name="银行", sort_order=0, sw_boards="银行"))
            self._seed(session, days)
            session.commit()

            service = SectorService(object())  # type: ignore[arg-type]
            service._warm_sector_valuation(session)

            repo = SectorRepository(session)
            row = repo.get_catalog("881155")
            assert row is not None
            assert row.valuation_start == "2026-01-05"
            assert row.valuation_end == "2026-01-07"
            assert len(repo.load_valuation_range("881155", date(2026, 1, 1), date(2026, 1, 31))) == 3

            # 再跑一次不该产生任何新的计算：覆盖区间已经齐了
            service._warm_sector_valuation(session)
            assert len(repo.load_valuation_range("881155", date(2026, 1, 1), date(2026, 1, 31))) == 3

    def test_history_push_moves_start_back_without_recomputing_tail(self) -> None:
        from sqlalchemy.orm import Session

        from app.domain.models import SectorCatalogRow
        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        with Session(engine) as session:
            session.add(SectorCatalogRow(code="881155", name="银行", sort_order=0, sw_boards="银行"))
            self._seed(session, ["2026-01-05", "2026-01-06"])
            session.commit()

            service = SectorService(object())  # type: ignore[arg-type]
            service._warm_sector_valuation(session)

            # 底座往前补了一段历史
            self._seed(session, ["2025-12-29", "2025-12-30"])
            session.commit()
            service._warm_sector_valuation(session)

            repo = SectorRepository(session)
            row = repo.get_catalog("881155")
            assert row is not None
            assert row.valuation_start == "2025-12-29"
            assert row.valuation_end == "2026-01-06"
            # 尾部两天的数据没被「整段重算」清空
            assert len(repo.load_valuation_range("881155", date(2026, 1, 5), date(2026, 1, 6))) == 2


    def test_upsert_overwrites_residual_row_without_pk_conflict(self) -> None:
        """并发残留的旧行不能让纯 INSERT 撞主键（回归：两个实例同时回填）。

        复现方式：不清空区间，直接对已存在的 (sector_code, trade_date) 再写一次，
        等价于另一个进程先一步插入了同一天的行。
        """
        from sqlalchemy.orm import Session

        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        base = {
            "trade_date": "2026-01-05",
            "avg_pb": Decimal("1"),
            "weighted_pe": Decimal("10"),
            "weighted_pb": Decimal("1"),
            "sample_size": 2,
        }
        with Session(engine) as session:
            repo = SectorRepository(session)
            repo.upsert_valuation("881155", [dict(base, avg_pe=Decimal("10"))], "src")
            session.commit()
            repo.upsert_valuation("881155", [dict(base, avg_pe=Decimal("12"))], "src")
            session.commit()

            rows = repo.load_valuation_range("881155", date(2026, 1, 1), date(2026, 1, 31))
            assert len(rows) == 1
            assert Decimal(str(rows[0].avg_pe)) == Decimal("12")


class TestCompactValuationRepo:
    """方案 A 紧凑结构：板块维度、定点整数估值、整日替换与索引可查。"""

    @staticmethod
    def _engine():
        from sqlalchemy import create_engine

        from app.domain.models import (
            SectorBoardRow,
            SectorValuationDailyRow,
            StockValuationDailyRow,
        )

        engine = create_engine("sqlite://")
        for table in (
            SectorBoardRow.__table__,
            StockValuationDailyRow.__table__,
            SectorValuationDailyRow.__table__,
        ):
            table.create(engine)
        return engine

    @staticmethod
    def _pv(code: str, day: str, board: str | None, pe: str, pb: str, mv: str):
        return StockValuationPoint(
            code=code,
            trade_date=day,
            board_name=board,
            stock_name=f"{code}-name",
            pe_ttm=Decimal(pe),
            pb_mrq=Decimal(pb),
            total_mv=Decimal(mv),
        )

    def test_replace_day_creates_board_dimension_and_keeps_exact_decimals(self) -> None:
        from sqlalchemy import text
        from sqlalchemy.orm import Session

        from app.domain.models import SectorBoardRow
        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        with Session(engine) as session:
            repo = SectorRepository(session)
            wrote = repo.replace_day(
                "2026-12-25",
                [
                    self._pv("600000", "2026-12-25", "银行Ⅱ", "12.345678", "0.503800", "4133238759558.6"),
                    self._pv("000001", "2026-12-25", "银行Ⅱ", "-3732650.640913", "-1.475940", "24060780.0"),
                    self._pv("300750", "2026-12-25", "电池", "25.1", "3.5", "1000000000.00"),
                    self._pv("999999", "2026-12-25", None, "10", "1", "100"),
                ],
            )
            session.commit()
            assert wrote == 3
            boards = session.query(SectorBoardRow).order_by(SectorBoardRow.name).all()
            assert [b.name for b in boards] == ["电池", "银行Ⅱ"]

            raw = session.execute(
                text(
                    "SELECT pe_ttm, pb_mrq, total_mv, typeof(pe_ttm) AS t "
                    "FROM stock_valuation_daily WHERE code = '600000'"
                )
            ).mappings().one()
            assert raw["pe_ttm"] == 12345678
            assert raw["pb_mrq"] == 503800
            assert raw["total_mv"] == 413323875955860
            assert raw["t"] == "integer"

            rows = repo.load_points(["银行Ⅱ"], date(2026, 12, 1), date(2026, 12, 31))
            assert len(rows) == 2
            by_code = {r.code: r for r in rows}
            assert by_code["600000"].pe_ttm == Decimal("12.345678")
            assert by_code["600000"].pb_mrq == Decimal("0.503800")
            assert by_code["600000"].total_mv == Decimal("4133238759558.6")
            assert by_code["000001"].pe_ttm == Decimal("-3732650.640913")

    def test_replace_day_is_idempotent_and_clears_same_day_aggregate(self) -> None:
        from sqlalchemy.orm import Session

        from app.domain.models import SectorValuationDailyRow
        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        with Session(engine) as session:
            session.add(
                SectorValuationDailyRow(
                    sector_code="881155",
                    trade_date="2026-12-25",
                    avg_pe="1",
                    avg_pb="1",
                    weighted_pe="1",
                    weighted_pb="1",
                    sample_size=1,
                    source="test",
                )
            )
            session.flush()
            repo = SectorRepository(session)
            repo.replace_day("2026-12-25", [self._pv("A", "2026-12-25", "银行", "5", "0.5", "100")])
            session.commit()
            assert (
                session.query(SectorValuationDailyRow)
                .filter(SectorValuationDailyRow.trade_date == "2026-12-25")
                .count()
                == 0
            )
            repo.replace_day("2026-12-25", [self._pv("B", "2026-12-25", "银行Ⅱ", "8", "0.8", "200")])
            session.commit()
            rows = repo.load_points(["银行", "银行Ⅱ"], date(2026, 12, 1), date(2026, 12, 31))
            assert [r.code for r in rows] == ["B"]
            # 换名不会重复建同名板块
            assert sorted(repo.board_names()) == ["银行", "银行Ⅱ"]

    def test_load_points_filters_boards_and_date_range(self) -> None:
        from sqlalchemy.orm import Session

        from app.repository.sector_repo import SectorRepository

        engine = self._engine()
        with Session(engine) as session:
            repo = SectorRepository(session)
            repo.replace_day(
                "2026-12-24",
                [
                    self._pv("A", "2026-12-24", "银行", "5", "0.5", "100"),
                    self._pv("B", "2026-12-24", "半导体", "50", "5", "300"),
                ],
            )
            repo.replace_day(
                "2026-12-25",
                [
                    self._pv("A", "2026-12-25", "银行", "6", "0.6", "100"),
                    self._pv("C", "2026-12-25", "银行", "7", "0.7", "100"),
                ],
            )
            session.commit()
            hit = repo.load_points(["银行"], date(2026, 12, 25), date(2026, 12, 25))
            assert [r.code for r in hit] == ["A", "C"]
            assert repo.load_points(["不存在"], date(2026, 12, 1), date(2026, 12, 31)) == []
            cov = repo.valuation_coverage()
            assert cov == ("2026-12-24", "2026-12-25")
            assert repo.existing_dates(date(2026, 12, 1), date(2026, 12, 31)) == {
                "2026-12-24",
                "2026-12-25",
            }


class TestMarketCodeWhitelist:
    """对照大盘必须走白名单：非法值会被拼进上游 URL 并落 daily_ohlcv。"""

    def test_whitelist_covers_known_indexes(self) -> None:
        from app.service.sector_service import MARKET_CODES

        assert "SH000001" in MARKET_CODES
        assert "SZ399106" in MARKET_CODES

    def test_lowercase_and_traversal_not_in_whitelist(self) -> None:
        from app.service.sector_service import MARKET_CODES

        # 小写 sh000001 经 ths_code 会变成 hs_000001（平安银行），必须先拦下
        assert "sh000001" not in MARKET_CODES
        assert "../../x" not in MARKET_CODES

    def test_controller_rejects_unknown_market_code(self) -> None:
        from app.controller import sector as controller

        src = inspect.getsource(controller.sector_detail)
        assert "MARKET_CODES" in src, "详情接口必须校验对照指数白名单"


class TestBandSamplePolicy:
    """板块估值带与个股同口径：周抽样 + IQR 去极值，价格线不动。"""

    def test_pe_band_samples_are_thinned(self) -> None:
        """5 年日频序列必须被抽稀到量级 250 点，否则分位等于在算价格分布。"""
        from app.service.sector_service import _band_positive

        values = [Decimal(str(v)) for v in range(1, 1261)]
        band = _band_positive(values)
        assert 200 <= band.sampleSize <= 400

    def test_index_band_keeps_every_point(self) -> None:
        """板块指数是趋势序列，抽样与去极值都会让分位失真，必须逐点。"""
        from app.service.sector_service import _band

        values = [Decimal(str(v)) for v in range(1, 1261)]
        band = _band(values)
        assert band.sampleSize == 1260

    def test_short_range_not_collapsed(self) -> None:
        """区间只有 60 天时不得被抽样压到十几个点。"""
        from app.service.sector_service import _band_positive

        values = [Decimal(str(v)) for v in range(1, 61)]
        band = _band_positive(values)
        assert band.sampleSize == 60


class TestCyclicalHint:
    """强周期行业必须给出「PE 分位容易反向」的提示。"""

    @pytest.mark.parametrize("name", ["钢铁", "煤炭开采", "有色金属", "基础化工", "航运港口"])
    def test_cyclical_names_hit(self, name: str) -> None:
        from app.service.sector_service import _cyclical_hint

        assert _cyclical_hint(name) is not None

    @pytest.mark.parametrize("name", ["白酒", "半导体", "银行", "医疗服务"])
    def test_non_cyclical_names_miss(self, name: str) -> None:
        from app.service.sector_service import _cyclical_hint

        assert _cyclical_hint(name) is None
