"""仓储层单元测试。

用途: 验证幂等 upsert、去重裁剪与「不覆写有效值」的保护逻辑。
模块: tests.unit.test_repositories
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.datasource.base import MetricRow
from app.domain.fund_event import EVENT_DIVIDEND, EVENT_SPLIT, FundEvent
from app.domain.models import Base, DailyMetric, SearchHistory, Stock
from app.repository.coverage_repo import MetricsCoverageRepository
from app.repository.fund_repo import FundEventRepository, FundRepository
from app.repository.history_repo import SearchHistoryRepository
from app.repository.metrics_repo import MetricsRepository
from app.repository.stock_repo import StockRepository


@pytest.fixture()
def session(tmp_path) -> Session:
    """临时 SQLite 会话。"""
    engine = create_engine(f"sqlite:///{(tmp_path / 'repo.db').as_posix()}", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _row(d: date, *, price="10", pe="20", pb="1.5", source="t", is_sample=False) -> MetricRow:
    """构造一行测试数据。"""
    return MetricRow(
        trade_date=d,
        close_price=Decimal(price) if price else None,
        adjusted_close=Decimal(price) if price else None,
        pe_ttm=Decimal(pe) if pe else None,
        pb_mrq=Decimal(pb) if pb else None,
        source=source,
        is_sample=is_sample,
    )


class TestStockRepository:
    """stocks 表。"""

    def test_upsert_inserts_then_updates(self, session: Session) -> None:
        """首次插入，再次调用更新而非重复插入。"""
        repo = StockRepository(session)
        s1 = repo.upsert("A_SHARE", "600519", "贵州茅台", "CNY", "GZMT")
        session.commit()
        s2 = repo.upsert("A_SHARE", "600519", "贵州茅台A", "CNY", "GZMT")
        session.commit()
        assert s1.id == s2.id
        assert repo.count() == 1
        assert repo.get_by_market_code("A_SHARE", "600519").name == "贵州茅台A"

    def test_local_search_by_pinyin_prefix(self, session: Session) -> None:
        """拼音前缀匹配。"""
        repo = StockRepository(session)
        repo.upsert("A_SHARE", "600519", "贵州茅台", "CNY", "GZMT")
        repo.upsert("A_SHARE", "600036", "招商银行", "CNY", "ZSYH")
        session.commit()
        assert [s.code for s in repo.search_local("GZ", None, 5)] == ["600519"]
        assert [s.code for s in repo.search_local("ZSYH", None, 5)] == ["600036"]

    def test_local_search_market_filter(self, session: Session) -> None:
        """市场过滤生效。"""
        repo = StockRepository(session)
        repo.upsert("HK", "00700", "腾讯控股", "HKD", "TXKG")
        session.commit()
        assert repo.search_local("00700", "A_SHARE", 5) == []
        assert len(repo.search_local("00700", "HK", 5)) == 1


class TestMetricsRepository:
    """daily_metrics 表。"""

    def test_bulk_upsert_inserts(self, session: Session) -> None:
        """首次批量写入。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        n = repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6)), _row(date(2025, 1, 7))])
        session.commit()
        assert n == 2
        assert repo.count_range(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31)) == 2

    def test_bulk_upsert_is_idempotent(self, session: Session) -> None:
        """重复写入同样数据不产生新行。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        rows = [_row(date(2025, 1, 6)), _row(date(2025, 1, 7))]
        repo.bulk_upsert(stock.id, rows)
        session.commit()
        repo.bulk_upsert(stock.id, rows)
        session.commit()
        assert repo.count_range(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31)) == 2

    def test_none_values_do_not_overwrite_existing(self, session: Session) -> None:
        """缺值不覆写已有有效值（保护数据完整性）。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6), price="10", pe="20")])
        session.commit()
        # 第二次 PE 缺失，不应把已有的 20 抹掉
        repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6), price="11", pe=None)])
        session.commit()
        session.expunge_all()
        loaded = session.execute(select(DailyMetric)).scalar_one()
        assert loaded.pe_ttm == Decimal("20")
        assert loaded.close_price == Decimal("11")

    def test_non_none_values_do_overwrite(self, session: Session) -> None:
        """新值非空时覆盖旧值（数据修正场景）。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6), pe="20")])
        session.commit()
        repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6), pe="25")])
        session.commit()
        session.expunge_all()
        assert session.execute(select(DailyMetric)).scalar_one().pe_ttm == Decimal("25")

    def test_sample_leftover_cleared_when_real_source_lacks_field(
        self, session: Session
    ) -> None:
        """真实来源未提供某字段时，示例残留必须清空而不是留在真实行上。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        stock_id = stock.id
        repo = MetricsRepository(session)

        # 先落入带完整 PE/PB 的示例行
        repo.bulk_upsert(stock_id, [_row(date(2025, 1, 6), source="sample", is_sample=True)])
        session.commit()

        # 真实来源只提供价格（模拟真实估值尚未更新到当日）
        repo.bulk_upsert(
            stock_id,
            [_row(date(2025, 1, 6), price="1277.50", pe="", pb="", source="eastmoney")],
        )
        session.commit()
        session.expunge_all()

        row = session.execute(select(DailyMetric)).scalar_one()
        assert row.is_sample is False
        assert row.close_price == Decimal("1277.5000")
        assert row.pe_ttm is None, "示例 PE 不得以真实数据的身份留存"
        assert row.pb_mrq is None, "示例 PB 不得以真实数据的身份留存"
        assert row.source == "eastmoney"

    def test_sample_row_does_not_overwrite_real_values(self, session: Session) -> None:
        """瞬时降级返回的示例数据不得改写真实行已有的数值。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        stock_id = stock.id
        repo = MetricsRepository(session)

        repo.bulk_upsert(
            stock_id,
            [_row(date(2025, 1, 6), price="1277.50", pe="31.20", pb="10.10", source="eastmoney")],
        )
        session.commit()
        # 随后一次降级回源返回了伪造值
        repo.bulk_upsert(
            stock_id,
            [_row(date(2025, 1, 6), price="100", pe="20", pb="1.5", source="sample", is_sample=True)],
        )
        session.commit()
        session.expunge_all()

        row = session.execute(select(DailyMetric)).scalar_one()
        assert row.close_price == Decimal("1277.5000"), "真实价格不得被示例值覆盖"
        assert row.pe_ttm == Decimal("31.2000")
        assert row.pb_mrq == Decimal("10.1000")
        assert row.is_sample is False
        assert row.source == "eastmoney"

    def test_sample_flag_is_downgraded_not_upgraded(self, session: Session) -> None:
        """真实数据可以「洗掉」示例标记，反之不行。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        stock_id = stock.id  # expunge 后不能再访问 ORM 属性，提前取出

        repo = MetricsRepository(session)
        repo.bulk_upsert(stock_id, [_row(date(2025, 1, 6), is_sample=True)])
        session.commit()
        repo.bulk_upsert(stock_id, [_row(date(2025, 1, 6), is_sample=False)])
        session.commit()
        session.expunge_all()
        assert session.execute(select(DailyMetric)).scalar_one().is_sample is False

        # 反向：真实 -> 示例不应发生
        repo.bulk_upsert(stock_id, [_row(date(2025, 1, 6), is_sample=True)])
        session.commit()
        session.expunge_all()
        assert session.execute(select(DailyMetric)).scalar_one().is_sample is False

    def test_fetch_range_is_ascending_and_bounded(self, session: Session) -> None:
        """区间查询升序且边界正确。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        base = date(2025, 1, 6)
        repo.bulk_upsert(stock.id, [_row(base + timedelta(days=i)) for i in range(10)])
        session.commit()
        got = repo.fetch_range(stock.id, datetime(2025, 1, 8), datetime(2025, 1, 10))
        assert len(got) == 3
        assert [r.trade_date.day for r in got] == [8, 9, 10]

    def test_latest_date(self, session: Session) -> None:
        """最新交易日查询。"""
        stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY")
        session.flush()
        repo = MetricsRepository(session)
        repo.bulk_upsert(stock.id, [_row(date(2025, 1, 6)), _row(date(2025, 1, 20))])
        session.commit()
        assert repo.latest_date(stock.id) == datetime(2025, 1, 20)


class TestSearchHistoryRepository:
    """search_histories 表。"""

    def test_upsert_dedups_and_moves_to_front(self, session: Session) -> None:
        """重复记录刷新时间而非新增。"""
        repo = SearchHistoryRepository(session)
        repo.upsert("c-1", "A_SHARE", "600519", "贵州茅台", None, keep=20)
        session.commit()
        first = repo.list_recent("c-1", 5)[0]
        t1 = first.searched_at
        # 手动回拨时间，模拟先后顺序
        first.searched_at = t1 - timedelta(hours=1)
        session.commit()

        repo.upsert("c-1", "A_SHARE", "600519", "贵州茅台", None, keep=20)
        session.commit()
        assert repo.count("c-1") == 1
        assert repo.list_recent("c-1", 5)[0].searched_at > t1 - timedelta(hours=1)

    def test_trim_keeps_latest_n(self, session: Session) -> None:
        """超限裁剪保留最新 N 条。"""
        repo = SearchHistoryRepository(session)
        for i in range(8):
            repo.upsert("c-2", "A_SHARE", "6%05d" % i, f"标的{i}", None, keep=3)
            session.commit()
        assert repo.count("c-2") == 3
        codes = [h.code for h in repo.list_recent("c-2", 10)]
        assert codes == ["600007", "600006", "600005"]

    def test_per_client_isolation(self, session: Session) -> None:
        """不同 clientId 互不影响。"""
        repo = SearchHistoryRepository(session)
        repo.upsert("c-a", "A_SHARE", "600519", "A", None, keep=20)
        repo.upsert("c-b", "A_SHARE", "600519", "B", None, keep=20)
        session.commit()
        assert repo.count("c-a") == 1
        assert repo.count("c-b") == 1
        assert repo.list_recent("c-a", 5)[0].name == "A"

    def test_clear(self, session: Session) -> None:
        """清空该 clientId 的历史。"""
        repo = SearchHistoryRepository(session)
        repo.upsert("c-3", "A_SHARE", "600519", "A", None, keep=20)
        session.commit()
        assert repo.clear("c-3") == 1
        session.commit()
        assert repo.count("c-3") == 0

    def test_total_rows_bounded(self, session: Session) -> None:
        """多次写入后总行数不超过 keep。"""
        repo = SearchHistoryRepository(session)
        for i in range(30):
            repo.upsert("c-4", "A_SHARE", "6%05d" % i, f"标的{i}", None, keep=20)
        session.commit()
        total = session.execute(select(func.count(SearchHistory.id))).scalar_one()
        assert total == 20


def _stock(session: Session) -> Stock:
    """建一只股票并返回（覆盖表有外键指向 stocks）。"""
    stock = StockRepository(session).upsert("A_SHARE", "600519", "贵州茅台", "CNY", "GZMT")
    session.commit()
    return stock


class TestMetricsCoverageRepository:
    """已取数窗口的登记与合并规则（缓存充分性判定的依据）。"""

    def test_no_record_means_not_covered(self, session: Session) -> None:
        """从未回源过时不宣称已覆盖，否则历史永远不会被补上。"""
        stock = _stock(session)
        assert MetricsCoverageRepository(session).covers_start(stock.id, datetime(2025, 1, 1)) is False

    def test_mark_records_requested_window(self, session: Session) -> None:
        """登记的是请求窗口，起点更早即判未覆盖。"""
        repo = MetricsCoverageRepository(session)
        stock = _stock(session)
        repo.mark(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31))
        session.commit()

        assert repo.covers_start(stock.id, datetime(2025, 6, 1)) is True
        assert repo.covers_start(stock.id, datetime(2024, 12, 31)) is False
        record = repo.get(stock.id)
        assert record.start_date == datetime(2025, 1, 1)
        assert record.end_date == datetime(2025, 12, 31)

    def test_wider_window_extends_record(self, session: Session) -> None:
        """窗口变宽：取并集，起点回溯。"""
        repo = MetricsCoverageRepository(session)
        stock = _stock(session)
        repo.mark(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31))
        repo.mark(stock.id, datetime(2024, 1, 1), datetime(2025, 12, 31))
        session.commit()

        assert repo.covers_start(stock.id, datetime(2024, 1, 1)) is True
        assert repo.get(stock.id).end_date == datetime(2025, 12, 31)

    def test_narrower_window_does_not_shrink_record(self, session: Session) -> None:
        """窗口变窄：记录不得缩小，否则反复点 10 年/5 年会每次回源。"""
        repo = MetricsCoverageRepository(session)
        stock = _stock(session)
        repo.mark(stock.id, datetime(2024, 1, 1), datetime(2025, 12, 31))
        repo.mark(stock.id, datetime(2025, 6, 1), datetime(2025, 12, 31))
        session.commit()

        assert repo.get(stock.id).start_date == datetime(2024, 1, 1)
        assert repo.covers_start(stock.id, datetime(2024, 1, 1)) is True

    def test_overlapping_window_merges(self, session: Session) -> None:
        """窗口交叠：并集仍然连续，可以合并。"""
        repo = MetricsCoverageRepository(session)
        stock = _stock(session)
        repo.mark(stock.id, datetime(2024, 6, 1), datetime(2025, 6, 30))
        repo.mark(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31))
        session.commit()

        record = repo.get(stock.id)
        assert record.start_date == datetime(2024, 6, 1)
        assert record.end_date == datetime(2025, 12, 31)

    def test_disjoint_window_replaces_instead_of_merging(self, session: Session) -> None:
        """窗口完全不相交：以新窗口为准，不得合并出从未取过数的空档。"""
        repo = MetricsCoverageRepository(session)
        stock = _stock(session)
        repo.mark(stock.id, datetime(2023, 1, 1), datetime(2023, 12, 31))
        repo.mark(stock.id, datetime(2025, 1, 1), datetime(2025, 12, 31))
        session.commit()

        record = repo.get(stock.id)
        assert record.start_date == datetime(2025, 1, 1)
        assert record.end_date == datetime(2025, 12, 31)
        assert repo.covers_start(stock.id, datetime(2024, 1, 1)) is False


class TestBandCacheRepository:
    """估值带缓存：口径进键 + 并发写入不撞唯一约束。"""

    def _stock(self, session: Session) -> Stock:
        stock = Stock(market="A_SHARE", code="600519", name="贵州茅台")
        session.add(stock)
        session.flush()
        return stock

    def test_policy_key_separates_calibers(self) -> None:
        from app.repository.band_cache_repo import policy_key

        assert policy_key("QUANTILE") == "quantile|v2"        # 含算法版本，旧行不命中
        assert policy_key("QUANTILE", 1.5, 5) == "quantile|v2|k1.5|s5"
        assert policy_key("QUANTILE", None, 5) == "quantile|v2|k-|s5"
        assert policy_key("NORMAL", 1.5, 5) != policy_key("QUANTILE", 1.5, 5)

    def test_put_is_idempotent_and_repeatable(self, session: Session) -> None:
        """同一键重复写入只保留一行（并发时靠 upsert，不应抛 IntegrityError）。"""
        from app.domain.valuation import BandTriple
        from app.repository.band_cache_repo import BandCacheRepository

        repo = BandCacheRepository(session)
        stock = self._stock(session)
        start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
        for high in ("30", "31", "32"):
            repo.put(
                stock_id=stock.id, metric="PE", start=start, end=end,
                adjust="qfq", method="quantile|k1.5|s5",
                bands=BandTriple(high=Decimal(high), avg=Decimal("20"),
                                 low=Decimal("10"), sample_size=50, filtered_out=2),
            )
        session.commit()

        row = repo.get(
            stock.id, "PE", start, end, "qfq", "quantile|k1.5|s5", "0.8", "0.2"
        )
        assert row is not None
        assert row.high_value == Decimal("32")
        assert row.sample_size == 50
        assert session.execute(
            select(func.count()).select_from(type(row))
        ).scalar_one() == 1

    def test_different_policy_does_not_share_row(self, session: Session) -> None:
        """口径不同必须是两条缓存，不能互相命中。"""
        from app.domain.valuation import BandTriple
        from app.repository.band_cache_repo import BandCacheRepository

        repo = BandCacheRepository(session)
        stock = self._stock(session)
        start, end = datetime(2024, 1, 1), datetime(2024, 12, 31)
        for method, high in (("quantile|k1.5|s5", "30"), ("quantile", "40")):
            repo.put(
                stock_id=stock.id, metric="PE", start=start, end=end,
                adjust="qfq", method=method,
                bands=BandTriple(high=Decimal(high), avg=Decimal("20"),
                                 low=Decimal("10"), sample_size=50, filtered_out=0),
            )
        session.commit()

        a = repo.get_band(stock.id, "PE", start, end, "qfq", "quantile|k1.5|s5", "0.8", "0.2")
        b = repo.get_band(stock.id, "PE", start, end, "qfq", "quantile", "0.8", "0.2")
        assert a is not None and b is not None
        assert a.high == Decimal("30") and b.high == Decimal("40")


class TestFundEventRepository:
    """fund_events：整段替换、按日期升序读回。"""

    def test_replace_all_and_fetch_all(self, session: Session) -> None:
        FundRepository(session).upsert("000001", "华夏成长混合", "", "", "混合型")
        repo = FundEventRepository(session)
        events = [
            FundEvent(day=date(2007, 1, 12), kind=EVENT_DIVIDEND, value=Decimal("0.831")),
            FundEvent(day=date(2021, 10, 22), kind=EVENT_SPLIT, value=Decimal("2")),
        ]
        assert repo.replace_all("000001", events) == 2
        loaded = repo.fetch_all("000001")
        assert [(e.day, e.kind, e.value) for e in loaded] == [
            (date(2007, 1, 12), EVENT_DIVIDEND, Decimal("0.831")),
            (date(2021, 10, 22), EVENT_SPLIT, Decimal("2")),
        ]
        # 再次整段替换：旧记录不残留（事件表是全历史快照，不是增量）
        assert repo.replace_all("000001", events[1:]) == 1
        assert [(e.day, e.kind) for e in repo.fetch_all("000001")] == [
            (date(2021, 10, 22), EVENT_SPLIT),
        ]
