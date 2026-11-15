"""缓存行为集成测试。

用途: 验证「重复查询优先读缓存」的实际生效情况，以及缓存不污染口径。
模块: tests.integration.test_cache
作者: WorkBuddy
创建/更新/update: 2026-09-15
"""

from __future__ import annotations

from datetime import date

from tests.conftest import FakeProvider, build_rows, unwrap
from tests.integration.test_api_chart import DAYS, END_S, HIT, START, START_S


def _chart(client, **params):
    """请求图表接口。"""
    q = {"start": START_S, "end": END_S}
    q.update(params)
    return client.get("/api/v1/stocks/A_SHARE/600519/valuation-chart", params=q)


def _provider():
    """带固定序列的 provider。"""
    return FakeProvider(rows=build_rows(START, DAYS), hits=[HIT])


class TestReadFromCache:
    """重复查询命中缓存。"""

    def test_second_request_hits_cache(self, client_factory) -> None:
        """第二次相同查询 fromCache 为 True。"""
        prov = _provider()
        with client_factory([prov]) as c:
            first = unwrap(_chart(c))
            assert first["meta"]["fromCache"] is False, "首次必须回源"

            second = unwrap(_chart(c))
            assert second["meta"]["fromCache"] is True, "第二次应命中缓存"

    def test_provider_called_only_once(self, client_factory) -> None:
        """缓存命中时不再调用上游。"""
        prov = _provider()
        with client_factory([prov]) as c:
            _chart(c)
            calls_after_first = len(prov.fetch_calls)
            for _ in range(3):
                _chart(c)
            assert len(prov.fetch_calls) == calls_after_first == 1

    def test_cached_result_is_identical(self, client_factory) -> None:
        """缓存与回源结果完全一致（不是近似）。"""
        prov = _provider()
        with client_factory([prov]) as c:
            first = unwrap(_chart(c))
            second = unwrap(_chart(c))
            assert first["points"] == second["points"]
            assert first["bands"] == second["bands"]

    def test_force_refresh_on_freshness_expiry(self, client_factory) -> None:
        """区间终点推进超过新鲜度阈值时应回源。"""
        prov = _provider()
        with client_factory([prov]) as c:
            _chart(c)
            assert len(prov.fetch_calls) == 1
            # 把终点推到远未来：最新缓存行已明显落后，必须回源
            c.get(
                "/api/v1/stocks/A_SHARE/600519/valuation-chart",
                params={"start": START_S, "end": "2026-09-15"},
            )
            assert len(prov.fetch_calls) == 2, "缓存过期应触发回源"


class TestCacheIsolation:
    """不同口径/区间不得串用缓存。"""

    def test_different_adjust_gets_separate_bands(self, client_factory) -> None:
        """估值带缓存键含 adjust，不同复权方式各自计算。"""
        prov = _provider()
        with client_factory([prov]) as c:
            qfq = unwrap(_chart(c, adjust="QFQ"))
            none_ = unwrap(_chart(c, adjust="NONE"))
            # 价格线在两种口径下各自成立
            assert qfq["meta"]["adjust"] == "QFQ"
            assert none_["meta"]["adjust"] == "NONE"

    def test_different_range_gets_separate_bands(self, client_factory) -> None:
        """区间不同则分位数不同，不得复用。"""
        prov = _provider()
        with client_factory([prov]) as c:
            full = unwrap(_chart(c))
            partial = unwrap(_chart(c, start="2025-01-13", end=END_S))
            assert full["bands"]["price"] != partial["bands"]["price"], "不同区间分位数应不同"

    def test_different_percentiles_recompute(self, client_factory) -> None:
        """分位点变化时结果随之变化（说明没有错误复用）。"""
        prov = _provider()
        with client_factory([prov]) as c:
            a = unwrap(_chart(c))
            b = unwrap(_chart(c, highPercentile="0.9", lowPercentile="0.1"))
            assert a["bands"]["pe"]["high"] != b["bands"]["pe"]["high"]
            assert a["bands"]["pe"]["low"] != b["bands"]["pe"]["low"]

    def test_metrics_and_bands_cache_shared_across_metric_switch(self, client_factory) -> None:
        """切换指标按钮不应触发额外回源（估值带全量返回）。"""
        prov = _provider()
        with client_factory([prov]) as c:
            _chart(c, activeMetric="PE")
            calls = len(prov.fetch_calls)
            _chart(c, activeMetric="PB")
            _chart(c, activeMetric="PRICE")
            assert len(prov.fetch_calls) == calls, "切换指标不应回源"


class TestFallbackIsNotPinned:
    """降级示例数据不得被当作新鲜缓存长期钉住（数据诚实性）。"""

    @staticmethod
    def _sample_provider():
        """返回纯示例数据的 provider（模拟上游全部不可用）。"""
        return FakeProvider(rows=build_rows(START, DAYS, source="sample"), hits=[HIT])

    @staticmethod
    def _real_rows(pe_base: int = 200):
        """返回真实数据行，PE 序列与示例数据不同，便于区分估值带。"""
        return build_rows(START, DAYS, pe_series=[pe_base + i for i in range(DAYS)])

    def test_all_sample_cache_is_not_reused(self, client_factory) -> None:
        """区间内全是示例数据时必须回源重试，不得直接命中缓存。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            first = unwrap(_chart(c))
            assert first["meta"]["isSample"] is True
            assert len(prov.fetch_calls) == 1

            second = unwrap(_chart(c))
            assert len(prov.fetch_calls) == 2, "示例数据不得被缓存钉住，必须回源重试"
            assert second["meta"]["fromCache"] is False

    def test_mixed_fetch_purges_sample_rows_at_write_time(self, client_factory) -> None:
        """同一次回源里既有真实行又有示例行时，示例行必须当场被清掉。"""
        rows = build_rows(START, DAYS, pe_series=[200 + i for i in range(DAYS)])
        for r in rows[7:]:  # 后 3 天是伪造的示例行
            r.source = "sample"
            r.is_sample = True
        prov = FakeProvider(rows=rows, hits=[HIT])

        with client_factory([prov]) as c:
            data = unwrap(_chart(c))
            assert len(data["points"]) == 7, "伪造行不得随真实行一起写入折线"
            assert data["meta"]["isSample"] is False
            assert data["points"][-1]["pe"] == "206.0000"

    def test_dirty_mixed_cache_self_heals(self, client_factory) -> None:
        """库内遗留的「真实+示例」脏缓存必须回源自愈，而不是被当作缓存命中。"""
        prov = _provider()
        with client_factory([prov]) as c:
            container = c.app.state.container
            # 直接写库，模拟旧版本遗留的混杂缓存（不经过 service 的清理逻辑）
            with container.db.transaction() as s:
                from app.repository.metrics_repo import MetricsRepository
                from app.repository.stock_repo import StockRepository

                stock = StockRepository(s).upsert(
                    market="A_SHARE", code="600519", name="贵州茅台",
                    currency="CNY", pinyin="GZMT",
                )
                dirty = build_rows(START, DAYS)
                for r in dirty[5:]:
                    r.source = "sample"
                    r.is_sample = True
                MetricsRepository(s).bulk_upsert(stock.id, dirty)

            data = unwrap(_chart(c))
            assert len(prov.fetch_calls) == 1, "含示例行的缓存必须触发回源，不得直接复用"
            assert data["meta"]["isSample"] is False, "回源后应自愈为纯真实数据"
            assert len(data["points"]) == DAYS

    def test_real_data_replaces_sample_and_then_caches(self, client_factory) -> None:
        """上游恢复后真实值覆盖示例值，且此后恢复正常缓存。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            assert unwrap(_chart(c))["meta"]["isSample"] is True

            prov.set_rows(self._real_rows())
            recovered = unwrap(_chart(c))
            assert recovered["meta"]["isSample"] is False, "真实数据必须覆盖示例标记"
            assert recovered["meta"]["source"] == "fake"
            assert len(prov.fetch_calls) == 2

            # 已有真实数据后，缓存恢复生效
            cached = unwrap(_chart(c))
            assert cached["meta"]["fromCache"] is True
            assert len(prov.fetch_calls) == 2, "真实数据就绪后不应再回源"

    def test_bands_recomputed_after_fallback_replaced(self, client_factory) -> None:
        """底层数据由示例换成真实后，估值带必须重算而不是复用旧分位。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            sample_bands = unwrap(_chart(c))["bands"]["pe"]
            assert sample_bands["high"] == "96.7500", "示例 PE 90..99 的 P75"

            prov.set_rows(self._real_rows(pe_base=200))
            real_bands = unwrap(_chart(c))["bands"]["pe"]
            # PE 200..209 -> P75 = 200 + (209-200)*0.75 = 206.75
            assert real_bands["high"] == "206.7500", "估值带必须基于新数据重算"
            assert real_bands["avg"] == "204.5000"
            assert real_bands["low"] == "202.2500"
            assert real_bands["high"] != sample_bands["high"]

    def test_stored_metrics_flag_is_downgraded(self, client_factory) -> None:
        """库内 is_sample 标记应随真实数据落库降为 False。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            _chart(c)
            prov.set_rows(self._real_rows())
            unwrap(_chart(c))

            container = c.app.state.container
            with container.db.session() as s:
                from app.repository.metrics_repo import MetricsRepository
                from app.repository.stock_repo import StockRepository

                stock = StockRepository(s).get_by_market_code("A_SHARE", "600519")
                assert stock is not None
                rows = MetricsRepository(s).fetch_range(
                    stock.id, date(2025, 1, 1), date(2025, 12, 31)
                )
                assert len(rows) == DAYS
                assert all(r.is_sample is False for r in rows), "不得残留示例标记"


    def test_sample_rows_purged_when_real_data_covers_part_of_range(
        self, client_factory
    ) -> None:
        """真实数据只覆盖部分区间时，剩余的示例行必须被清除而不是留在折线上。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            assert len(unwrap(_chart(c))["points"]) == DAYS

            # 真实来源只提供前 6 个交易日（模拟「最新行情尚未覆盖到今天」）
            real_partial = build_rows(START, 6, pe_series=[200 + i for i in range(6)])
            prov.set_rows(real_partial)
            data = unwrap(_chart(c))

            assert data["meta"]["isSample"] is False, "不得残留示例标记"
            assert len(data["points"]) == 6, "未被真实数据覆盖的示例点必须被清除"
            assert data["points"][-1]["date"] == "2025-01-13", "末点应为真实数据末日"
            assert data["points"][-1]["pe"] == "205.0000"

            container = c.app.state.container
            with container.db.session() as s:
                from app.repository.metrics_repo import MetricsRepository
                from app.repository.stock_repo import StockRepository

                stock = StockRepository(s).get_by_market_code("A_SHARE", "600519")
                rows = MetricsRepository(s).fetch_range(
                    stock.id, date(2025, 1, 1), date(2025, 12, 31)
                )
                assert len(rows) == 6
                assert all(r.is_sample is False for r in rows)

    def test_sample_rows_kept_when_still_fallback(self, client_factory) -> None:
        """仍处于降级状态（拿不到真实数据）时不得清除示例行。"""
        prov = self._sample_provider()
        with client_factory([prov]) as c:
            unwrap(_chart(c))
            data = unwrap(_chart(c))
            assert data["meta"]["isSample"] is True
            assert len(data["points"]) == DAYS, "纯降级场景仍需保留可解释的展示数据"


class TestNoDuplicateRows:
    """幂等写入。"""

    def test_repeat_fetch_does_not_duplicate_metrics(self, client_factory) -> None:
        """多次回源不会在 daily_metrics 产生重复行。"""
        prov = _provider()
        with client_factory([prov]) as c:
            _chart(c)
            container = c.app.state.container
            with container.db.session() as s:
                from app.repository.metrics_repo import MetricsRepository
                from app.repository.stock_repo import StockRepository

                stock = StockRepository(s).get_by_market_code("A_SHARE", "600519")
                assert stock is not None
                repo = MetricsRepository(s)
                n1 = repo.count_range(stock.id, date(2025, 1, 1), date(2025, 12, 31))

            # 强制回源一次（推进终点使其过期）
            c.get(
                "/api/v1/stocks/A_SHARE/600519/valuation-chart",
                params={"start": START_S, "end": "2026-09-15"},
            )
            with container.db.session() as s:
                from app.repository.metrics_repo import MetricsRepository
                from app.repository.stock_repo import StockRepository

                stock = StockRepository(s).get_by_market_code("A_SHARE", "600519")
                repo = MetricsRepository(s)
                n2 = repo.count_range(stock.id, date(2025, 1, 1), date(2025, 12, 31))

            assert n1 == n2 == DAYS, f"行数应稳定为 {DAYS}，实际 {n1} -> {n2}"

    def test_stock_row_not_duplicated(self, client_factory) -> None:
        """标的解析多次也只落一行 stocks。"""
        prov = _provider()
        with client_factory([prov]) as c:
            for _ in range(3):
                _chart(c)
            container = c.app.state.container
            with container.db.session() as s:
                from app.repository.stock_repo import StockRepository

                assert StockRepository(s).count() == 1


#: 长序列：2024-01-01（周一）起 500 个工作日，约覆盖到 2025 年末
LONG_ROWS = build_rows(date(2024, 1, 1), 500)
#: 窄窗口起点（序列后段）
NARROW_START_S = LONG_ROWS[400].trade_date.isoformat()
#: 宽窗口起点（比窄窗口早约 110 个交易日）
WIDE_START_S = LONG_ROWS[110].trade_date.isoformat()
#: 窗口终点取序列末点本身，保证「末端新鲜」判据成立
LONG_END_S = LONG_ROWS[-1].trade_date.isoformat()


class TestRangeWideningBackfills:
    """扩大查询区间必须回源补历史，不得被既有缓存静默截断。

    回归缺陷: 原实现只判「最新一行离 end 是否够近」，区间起点被完全忽略。
    于是先查 3 年、再改查 10 年时，既有的 3 年缓存被判「充分」，不再回源，
    图表永远停在首次查询的起始日（行数少不是数据缺，只是当初没问过）。
    """

    @staticmethod
    def _long_provider() -> FakeProvider:
        """带两年多连续序列的 provider。"""
        return FakeProvider(rows=build_rows(date(2024, 1, 1), 500), hits=[HIT])

    def test_widening_start_triggers_refetch_and_backfill(self, client_factory) -> None:
        """起点提前时必须回源，且更早的历史真的出现在结果里。"""
        prov = self._long_provider()
        with client_factory([prov]) as c:
            narrow = unwrap(_chart(c, start=NARROW_START_S, end=LONG_END_S))
            assert narrow["points"][0]["date"] == NARROW_START_S
            assert len(prov.fetch_calls) == 1

            wide = unwrap(_chart(c, start=WIDE_START_S, end=LONG_END_S))
            assert len(prov.fetch_calls) == 2, "区间起点提前必须回源补历史"
            assert wide["points"][0]["date"] == WIDE_START_S, "更早的历史必须补上"
            assert len(wide["points"]) > len(narrow["points"])
            assert wide["meta"]["fromCache"] is False

    def test_same_wide_range_second_time_hits_cache(self, client_factory) -> None:
        """补过一次之后，同样的宽区间应恢复缓存命中。"""
        prov = self._long_provider()
        with client_factory([prov]) as c:
            _chart(c, start=NARROW_START_S, end=LONG_END_S)
            _chart(c, start=WIDE_START_S, end=LONG_END_S)
            assert len(prov.fetch_calls) == 2

            again = unwrap(_chart(c, start=WIDE_START_S, end=LONG_END_S))
            assert len(prov.fetch_calls) == 2, "宽区间已取过数，不应再回源"
            assert again["meta"]["fromCache"] is True

    def test_narrow_after_wide_not_refetched(self, client_factory) -> None:
        """宽窗口之后查窄窗口，缓存记录不得被缩小导致多余回源。"""
        prov = self._long_provider()
        with client_factory([prov]) as c:
            _chart(c, start=WIDE_START_S, end=LONG_END_S)
            assert len(prov.fetch_calls) == 1

            narrow = unwrap(_chart(c, start=NARROW_START_S, end=LONG_END_S))
            assert len(prov.fetch_calls) == 1, "窄窗口已被宽窗口覆盖，不应回源"
            assert narrow["points"][0]["date"] == NARROW_START_S

    def test_widened_range_points_match_full_series(self, client_factory) -> None:
        """补历史后的点数应与直接查宽区间一致（不是两次结果的拼接误差）。"""
        rows = build_rows(date(2024, 1, 1), 500)
        window = [r for r in rows if WIDE_START_S <= r.trade_date.isoformat() <= LONG_END_S]

        narrow_prov = self._long_provider()
        with client_factory([narrow_prov]) as c:
            _chart(c, start=NARROW_START_S, end=LONG_END_S)
            widened = unwrap(_chart(c, start=WIDE_START_S, end=LONG_END_S))

        direct_prov = self._long_provider()
        with client_factory([direct_prov]) as c:
            direct = unwrap(_chart(c, start=WIDE_START_S, end=LONG_END_S))

        assert len(widened["points"]) == len(window) == len(direct["points"])
        assert widened["points"] == direct["points"]
        assert widened["bands"] == direct["bands"]
