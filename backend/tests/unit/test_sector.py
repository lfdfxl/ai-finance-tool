"""板块模块：映射归组、估值聚合口径、表清单同步。

对应需求「大盘数据增加板块信息」与「新增模块同步管理员的模块管理、
用户权限管理、数据表库生成维护以及备份功能」——模块新增/调整时，
表清单与备份清单必须一起改；本文件把这条约束固化成断言。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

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
        """板块三张表必须出现在备份或再生清单里。"""
        names = set(BUSINESS_TABLES) | set(REBUILDABLE_TABLES)
        assert {"sector_catalog", "sector_valuation_daily"} <= names
        assert "stock_valuation_daily" in set(REBUILDABLE_TABLES)


class TestValuationAggregate:
    """板块估值聚合口径：平均只取正值，加权走整体法。"""

    @staticmethod
    def _point(code: str, pe: str | None, pb: str | None, mv: str, day: str = "2026-01-05"):
        return StockValuationDailyRow(
            code=code,
            trade_date=day,
            board_name="半导体",
            stock_name=code,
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
        assert service._backfill_once(_Session()) == 1  # type: ignore[arg-type]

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
