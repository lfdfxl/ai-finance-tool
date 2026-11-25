"""同业对比服务的单元测试。

用途: 用确定性假数据锁定「中位数/排名/亏损股剔除/降级告警」等口径，
      不触网、不依赖任何真实行情。
模块: tests.unit.test_peer_service
作者: WorkBuddy
创建/更新时间: 2026-10-27
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Sequence

import pytest

from app.datasource.peer import (
    BoardMember,
    FinancialReport,
    IndustryMembership,
    Quote,
    to_decimal,
)
from app.dto.peer import METRIC_SPECS, PeerCompareQuery
from app.errors import InvalidParamError
from app.service.peer_service import (
    PeerService,
    _fmt,
    _mean,
    _median,
    normalize_codes,
)

#: 排名是 PeerService 的静态方法，单独取出来便于测试
_rank = PeerService._rank


# ------------------------------------------------------------------ 假数据源


def _quote(
    code: str,
    name: str,
    price: str = "10",
    pe: str = "10",
    pb: str = "1",
    mcap_yi: str = "100",
    change_pct: str = "1.0",
) -> Quote:
    """构造一只股票的行情快照（金额以元传入内部口径）。"""
    mcap = Decimal(mcap_yi) * Decimal("100000000")
    price_d = Decimal(price)
    return Quote(
        code=code,
        name=name,
        price=price_d,
        prev_close=price_d,
        change=Decimal("0"),
        change_pct=Decimal(change_pct),
        high=price_d,
        low=price_d,
        amount=Decimal("1000000000"),
        turnover_rate=Decimal("1.00"),
        volume_ratio=Decimal("1.00"),
        amplitude=Decimal("2.00"),
        pe_ttm=Decimal(pe),
        pe_dynamic=Decimal(pe),
        pe_static=Decimal(pe),
        pb=Decimal(pb),
        total_mcap=mcap,
        float_mcap=mcap,
        high_52w=price_d * Decimal("2"),
        low_52w=price_d / Decimal("2"),
        total_shares=Decimal("1000000000"),
        float_shares=Decimal("1000000000"),
        quote_time="2026-10-26 15:00:00",
    )


def _report(code: str, roe: str, net_margin: str) -> FinancialReport:
    """构造一份财报。"""
    return FinancialReport(
        code=code,
        report_date="2026-06-30",
        report_name="2026中报",
        roe=Decimal(roe),
        gross_margin=Decimal("50"),
        net_margin=Decimal(net_margin),
        debt_ratio=Decimal("30"),
        revenue_growth=Decimal("10"),
        profit_growth=Decimal("5"),
        revenue=Decimal("1000000000"),
        net_profit=Decimal("100000000"),
        eps=Decimal("1"),
        bps=Decimal("10"),
    )


class FakePeerProvider:
    """确定性的同业数据源。

    Args:
        quotes: 代码 -> Quote。
        industries: 代码 -> 行业归属。
        reports: 代码 -> 财报（缺失即模拟"取不到财报"）。
        boards: 板块代码 -> 成分股代码列表。
    """

    def __init__(
        self,
        quotes: Dict[str, Quote],
        industries: Dict[str, IndustryMembership],
        reports: Dict[str, FinancialReport],
        boards: Dict[str, Sequence[str]],
    ) -> None:
        self.quotes = quotes
        self.industries = industries
        self.reports = reports
        self.boards = boards

    def fetch_quotes(self, codes: Sequence[str]) -> Dict[str, Quote]:
        """返回预置行情。"""
        return {c: self.quotes[c] for c in codes if c in self.quotes}

    def fetch_industries(self, codes: Sequence[str]) -> Dict[str, IndustryMembership]:
        """返回预置行业归属。"""
        return {c: self.industries[c] for c in codes if c in self.industries}

    def fetch_financials_bulk(self, codes: Sequence[str]) -> Dict[str, FinancialReport]:
        """返回预置财报。"""
        return {c: self.reports[c] for c in codes if c in self.reports}

    def fetch_board_members(self, board_code: str) -> List[BoardMember]:
        """按板块返回成分股。"""
        return [
            BoardMember(code=c, name=self.quotes[c].name, secucode=f"{c}.SH")
            for c in self.boards.get(board_code, [])
            if c in self.quotes
        ]


def _industry(code: str, board: str = "1277", name: str = "白酒Ⅱ") -> IndustryMembership:
    """构造行业归属。"""
    return IndustryMembership(
        code=code, board_code=board, board_name=name, parent_name="食品饮料", level=2
    )


def _service(fake: FakePeerProvider, today: date = date(2026, 10, 27)) -> PeerService:
    """用假数据源构造服务。"""
    return PeerService(fake, today=today)  # type: ignore[arg-type]


# ------------------------------------------------------------------ 工具函数


class TestNormalizeCodes:
    """代码串归一化。"""

    def test_plain_and_prefixed(self):
        assert normalize_codes("600519,000858") == ["600519", "000858"]
        assert normalize_codes("sh600519, sz000858") == ["600519", "000858"]
        assert normalize_codes("600519.SH") == ["600519"]
        assert normalize_codes("SZ000858") == ["000858"]

    def test_dedup_keeps_order(self):
        assert normalize_codes("600519,000858,600519") == ["600519", "000858"]

    @pytest.mark.parametrize("raw", ["60051", "6005199", "60051A", "abc", "   "])
    def test_invalid(self, raw: str):
        with pytest.raises(InvalidParamError):
            normalize_codes(raw)


class TestStatHelpers:
    """中位数 / 均值 / 格式化 / 排名。"""

    def test_median(self):
        assert _median([]) is None
        assert _median([Decimal(3)]) == Decimal(3)
        assert _median([Decimal(3), Decimal(1), Decimal(2)]) == Decimal(2)
        assert _median([Decimal(1), Decimal(2), Decimal(3), Decimal(4)]) == Decimal("2.5")

    def test_mean(self):
        assert _mean([]) is None
        assert _mean([Decimal(1), Decimal(2), Decimal(3)]) == Decimal(2)

    def test_fmt(self):
        assert _fmt(None) is None
        assert _fmt(Decimal("1.234")) == "1.23"
        assert _fmt(Decimal("1.235")) == "1.24"
        # 金额转亿元
        assert _fmt(Decimal("1687585159717.98"), Decimal("100000000")) == "16875.85"

    def test_rank_asc(self):
        """PE 这类「越小越优」：20 在 [10,20,30] 中排第 2。"""
        rank = _rank(Decimal(20), [Decimal(10), Decimal(20), Decimal(30)], "asc")
        assert rank is not None
        assert (rank.rank, rank.total) == (2, 3)
        assert rank.percentile == "50.00"

    def test_rank_desc(self):
        """ROE 这类「越大越优」：30 在 [10,20,30] 中排第 1，分位 100。"""
        rank = _rank(Decimal(30), [Decimal(10), Decimal(20), Decimal(30)], "desc")
        assert rank is not None
        assert (rank.rank, rank.total) == (1, 3)
        assert rank.percentile == "100.00"

    def test_rank_ties_same_rank(self):
        """并列时同名次（标准竞赛排名）。"""
        rank = _rank(Decimal(10), [Decimal(10), Decimal(10), Decimal(20)], "asc")
        assert rank is not None
        assert rank.rank == 1
        assert rank.percentile == "0.00"

    def test_rank_insufficient(self):
        assert _rank(Decimal(10), [], "asc") is None
        assert _rank(Decimal(10), [Decimal(10)], "asc") is None
        assert _rank(None, [Decimal(1), Decimal(2)], "asc") is None
        assert _rank(Decimal(10), [Decimal(1), Decimal(2)], "none") is None


# ------------------------------------------------------------------ 服务


def _basic_fake() -> FakePeerProvider:
    """构造一个覆盖典型情形的假数据源。

    白酒Ⅱ 共 5 只：
      - 600001 龙头：PE 20、PB 5、ROE 20
      - 600002 老二：PE 30、PB 3、ROE 15
      - 600003 亏损：PE -5（应被剔除）、PB 2、ROE -3
      - 600004 低估：PE 10、PB 1、ROE 8
      - 600005 无财报：行情齐全但取不到财报
    另有 600900 属于银行Ⅱ（单一成分，用来验证"成分过少"告警）。
    """
    quotes = {
        "600001": _quote("600001", "甲酒", pe="20", pb="5", mcap_yi="1000"),
        "600002": _quote("600002", "乙酒", pe="30", pb="3", mcap_yi="500"),
        "600003": _quote("600003", "丙酒", pe="-5", pb="2", mcap_yi="100"),
        "600004": _quote("600004", "丁酒", pe="10", pb="1", mcap_yi="200"),
        "600005": _quote("600005", "戊酒", pe="40", pb="4", mcap_yi="300"),
        "600900": _quote("600900", "某行", pe="6", pb="0.6", mcap_yi="2000"),
    }
    industries = {
        "600001": _industry("600001"),
        "600002": _industry("600002"),
        "600003": _industry("600003"),
        "600004": _industry("600004"),
        "600005": _industry("600005"),
        "600900": _industry("600900", board="475", name="银行Ⅱ"),
    }
    reports = {
        "600001": _report("600001", "20", "30"),
        "600002": _report("600002", "15", "20"),
        "600003": _report("600003", "-3", "-5"),
        "600004": _report("600004", "8", "10"),
        # 600005 故意缺失
        "600900": _report("600900", "10", "40"),
    }
    boards = {
        "1277": ["600001", "600002", "600003", "600004", "600005"],
        "475": ["600900"],
    }
    return FakePeerProvider(quotes, industries, reports, boards)


class TestPeerService:
    """对比结果的口径与结构。"""

    def test_basic_shape(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600002,600004")
        )
        assert data.asOf == "2026-10-27"
        assert len(data.metrics) == len(METRIC_SPECS) == 17
        assert [s.code for s in data.stocks] == ["600001", "600002", "600004"]
        assert data.primaryIndustryCode == "1277"
        assert data.disclaimer
        assert data.fromCache is False

    def test_metrics_are_strings(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600002")
        )
        stock = data.stocks[0]
        assert stock.metrics["peTtm"] == "20.00"
        assert stock.metrics["pb"] == "5.00"
        assert stock.metrics["totalMarketCap"] == "1000.00"
        assert stock.metrics["roe"] == "20.00"
        assert stock.reportPeriod == "2026中报"

    def test_industry_median_excludes_loss_maker(self):
        """PE 中位数必须剔除 PE<=0 的亏损股（-5 不能参与）。"""
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600002")
        )
        bench = data.industries[0]
        assert bench.name == "白酒Ⅱ"
        assert bench.peerCount == 5
        assert bench.sampled == 5
        # 有效 PE = [20, 30, 10, 40] → 中位数 (20+30)/2 = 25
        assert bench.medians["peTtm"] == "25.00"
        # PB 全部为正 → [5,3,2,1,4] 中位 3
        assert bench.medians["pb"] == "3.00"

    def test_rank_uses_positive_pe_only(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600002,600004")
        )
        # 600004 PE=10，在有效同业 [10,20,30,40] 中最小 → 第 1
        low = next(s for s in data.stocks if s.code == "600004")
        assert low.ranks["peTtm"].rank == 1
        assert low.ranks["peTtm"].total == 4
        # 600001 PE=20 → 第 2
        lead = next(s for s in data.stocks if s.code == "600001")
        assert lead.ranks["peTtm"].rank == 2

    def test_rank_direction_desc_for_market_cap(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600002")
        )
        lead = data.stocks[0]
        assert lead.ranks["totalMarketCap"].rank == 1   # 1000 亿最大
        assert lead.ranks["totalMarketCap"].percentile == "100.00"

    def test_missing_financials_warns_and_keeps_row(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600005")
        )
        stock = next(s for s in data.stocks if s.code == "600005")
        assert "未取到财报数据" in stock.warnings
        assert stock.metrics["roe"] is None
        assert stock.metrics["peTtm"] == "40.00"   # 行情仍在
        assert stock.reportPeriod is None

    def test_small_industry_warns(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600900,600001")
        )
        assert any("成分股" in w for w in data.warnings)
        assert any("参考意义有限" in w for w in data.warnings)

    def test_two_industries(self):
        data = _service(_basic_fake()).compare(
            PeerCompareQuery(codes="600001,600900")
        )
        names = [b.name for b in data.industries]
        assert names == ["白酒Ⅱ", "银行Ⅱ"]
        assert data.stocks[1].industry is not None
        assert data.stocks[1].industry.name == "银行Ⅱ"

    def test_cache_hit(self):
        service = _service(_basic_fake())
        first = service.compare(PeerCompareQuery(codes="600001,600002"))
        second = service.compare(PeerCompareQuery(codes="600001,600002"))
        assert first.fromCache is False
        assert second.fromCache is True
        assert [s.code for s in second.stocks] == [s.code for s in first.stocks]

    def test_too_few_and_too_many(self):
        service = _service(_basic_fake())
        with pytest.raises(InvalidParamError):
            service.compare(PeerCompareQuery(codes="600001"))
        with pytest.raises(InvalidParamError):
            service.compare(
                PeerCompareQuery(codes="600001,600002,600003,600004,600005,600900,600901")
            )

    def test_missing_industry_degrades_without_rank(self):
        fake = _basic_fake()
        fake.industries.pop("600001")
        data = _service(fake).compare(PeerCompareQuery(codes="600001,600002"))
        stock = data.stocks[0]
        assert stock.industry is None
        assert stock.ranks == {}
        assert "未识别所属行业" in stock.warnings


class TestToDecimal:
    """上游数值解析的边界。"""

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("1.5", Decimal("1.5")),
            (2, Decimal("2")),
            ("-", None),
            ("--", None),
            ("", None),
            (None, None),
            ("abc", None),
        ],
    )
    def test_parse(self, raw, expected):
        assert to_decimal(raw) == expected


class TestDbCache:
    """同业对比结果落库：跨实例命中，且不再打上游。"""

    def test_second_service_hits_db_cache(self, tmp_path):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from app.domain.models import Base, MarketCache

        engine = create_engine(f"sqlite:///{tmp_path / 'peer-cache.db'}")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            first = _service(_basic_fake()).compare(
                PeerCompareQuery(codes="600001,600002,600004"), session
            )
            assert first.fromCache is False
            rows = session.query(MarketCache).filter(
                MarketCache.cache_key.like("peer-compare:%")
            ).all()
            assert len(rows) == 1, "对比结果应写入 market_cache"

            # 新实例内存缓存为空；清空行情数据后若仍返回结果，说明命中了 DB 缓存
            fake = _basic_fake()
            fake.quotes = {}
            second = _service(fake).compare(
                PeerCompareQuery(codes="600001,600002,600004"), session
            )
            assert second.fromCache is True
            assert [s.code for s in second.stocks] == ["600001", "600002", "600004"]
        engine.dispose()


class TestDbCache:
    """同业对比结果落库：跨实例命中，且不再打上游。"""

    def test_second_service_hits_db_cache(self, tmp_path):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        from app.domain.models import Base, MarketCache

        engine = create_engine(f"sqlite:///{tmp_path / 'peer-cache.db'}")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            first = _service(_basic_fake()).compare(
                PeerCompareQuery(codes="600001,600002,600004"), session
            )
            assert first.fromCache is False
            rows = session.query(MarketCache).filter(
                MarketCache.cache_key.like("peer-compare:%")
            ).all()
            assert len(rows) == 1, "对比结果应写入 market_cache"

            # 新实例内存缓存为空；清空行情数据后若仍返回结果，说明命中了 DB 缓存
            fake = _basic_fake()
            fake.quotes = {}
            second = _service(fake).compare(
                PeerCompareQuery(codes="600001,600002,600004"), session
            )
            assert second.fromCache is True
            assert [s.code for s in second.stocks] == ["600001", "600002", "600004"]
        engine.dispose()
