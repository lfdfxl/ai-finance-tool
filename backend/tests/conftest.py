"""pytest 公共夹具。

用途: 提供独立的临时数据库、测试用数据源与 TestClient。
模块: tests.conftest
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: pytest, fastapi.testclient

隔离原则:
    - 每个测试使用 ``tmp_path`` 下的独立 SQLite 文件，互不干扰；
    - 默认数据源链为 ``sample``，保证离线、确定性、可断言；
    - 需要精确数值断言时，通过 ``FakeProvider`` 注入固定序列。
"""

from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

import pytest
from fastapi.testclient import TestClient

# 保证 ``backend`` 在导入路径上
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# 并发度：宿主机逻辑核心（含超线程）的 2/3，不写死。
# 必须在这里设置环境变量：conftest 顶层代码早于 pytest_configure，
# 而 xdist 是在 pytest_configure 里读取 PYTEST_XDIST_AUTO_NUM_WORKERS 决定
# ``-n auto`` 的实际 worker 数。setdefault 保证用户显式设置的优先级更高。
from tests._parallel import worker_count  # noqa: E402

os.environ.setdefault("PYTEST_XDIST_AUTO_NUM_WORKERS", str(worker_count()))

from app.config import Settings, get_settings  # noqa: E402
from app.datasource.base import MetricRow, ProviderResult, StockHit  # noqa: E402
from app.datasource.registry import ProviderRegistry  # noqa: E402
from app.deps import Container  # noqa: E402
from app.domain.enums import Adjust, Market  # noqa: E402

#: 测试用匿名 clientId
TEST_CLIENT_ID = "test-client-0001"

#: 测试用初始管理员口令。不能用仓库里的默认值 Admin@123456 —— 启动守卫会拒绝，
#: 而且那正是公开仓库里必须避免的弱口令。
TEST_ADMIN_PASSWORD = "TestOnly#Admin2026"


class FakeProvider:
    """确定性假数据源，用于精确断言。

    Args:
        rows: 固定返回的指标行。
        hits: 固定返回的搜索结果。
        name: provider 名称。
        available_: 可用性开关，用于测试降级链。
    """

    license_note = "测试用假数据源，不产生任何真实数据。"

    def __init__(
        self,
        rows: Optional[Sequence[MetricRow]] = None,
        hits: Optional[Sequence[StockHit]] = None,
        name: str = "fake",
        available_: bool = True,
    ) -> None:
        self.name = name
        self._rows = list(rows or [])
        self._hits = list(hits or [])
        self._available = available_
        self.fetch_calls: List[dict] = []

    def available(self) -> bool:
        """可用性开关。"""
        return self._available

    def set_rows(self, rows: Sequence[MetricRow]) -> None:
        """替换后续返回的行，用于模拟「上游数据发生变化」。

        Args:
            rows: 新的指标行集合。
        """
        self._rows = list(rows)

    def search(self, keyword: str, market: Optional[Market], limit: int) -> Sequence[StockHit]:
        """返回预置命中，按市场过滤。"""
        out = [h for h in self._hits if market is None or h.market == market]
        if keyword:
            kw = keyword.upper()
            out = [h for h in out if kw in h.code.upper() or kw in h.name.upper()
                   or (h.pinyin and kw in h.pinyin.upper())]
        return out[:limit]

    def fetch_daily(self, market, code, name, start, end, adjust) -> ProviderResult:
        """返回预置行，并记录调用参数便于断言缓存行为。

        注意: ``is_sample`` 由实际返回的行推导，与真实 provider 保持一致
        （真实 provider 不会自报一个与数据不符的示例标记）。
        """
        self.fetch_calls.append(
            {"market": market, "code": code, "start": start, "end": end, "adjust": adjust}
        )
        rows = [r for r in self._rows if start <= r.trade_date <= end]
        return ProviderResult(
            rows=rows,
            provider=self.name,
            is_sample=any(r.is_sample for r in rows),
            sources={"price": self.name, "pe": self.name, "pb": self.name},
            granularity={"price": "DAILY", "pe": "DAILY", "pb": "DAILY"},
        )


def build_rows(
    start: date,
    days: int,
    *,
    source: str = "fake",
    base_price: int = 100,
    include_pe: bool = True,
    pe_series: Optional[Iterable[int]] = None,
) -> List[MetricRow]:
    """构造一段连续的确定性指标行（仅工作日）。

    Args:
        start: 起始日期。
        days: 交易日数量。
        source: 来源标识。
        base_price: 起始价格（整数，避免浮点）。
        include_pe: 是否填充 PE。
        pe_series: 显式指定 PE 序列（覆盖默认的 price-10）。

    Returns:
        MetricRow 列表。
    """
    rows: list[MetricRow] = []
    pe_values = list(pe_series) if pe_series is not None else None
    cur = start
    i = 0
    while len(rows) < days:
        if cur.weekday() < 5:
            price = Decimal(base_price + i)
            pe = None
            if pe_values is not None:
                pe = Decimal(pe_values[i]) if i < len(pe_values) else None
            elif include_pe:
                pe = Decimal(base_price + i - 10)
            rows.append(MetricRow(
                trade_date=cur,
                close_price=price,
                adjusted_close=price,
                pe_ttm=pe,
                pb_mrq=Decimal("1.5") + Decimal(i) / Decimal("10"),
                source=source,
                is_sample=(source == "sample"),
            ))
            i += 1
        cur += timedelta(days=1)
    return rows


@pytest.fixture()
def make_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """返回一个工厂：写入环境变量并产出指向临时库的 Settings。"""

    def _factory(**overrides) -> Settings:
        db_file = tmp_path / f"test_{abs(hash(str(overrides)))}.db"
        env = {
            "DATABASE_URL": f"sqlite:///{db_file.as_posix()}",
            "DATA_PROVIDER_CHAIN": "sample",
            "LOG_LEVEL": "WARNING",
            "ALLOW_SAMPLE_DATA": "true",
            "GF_SKILLS_APIKEY": "",
            # 启动守卫要求强密钥：测试统一给一个固定的长随机值（仅测试用）
            "AUTH_SECRET_KEY": "test-only-secret-key-0123456789abcdef0123456789abcdef",
            # 启动守卫拒绝公开的默认口令：测试用专用口令（见 TEST_ADMIN_PASSWORD）
            "ADMIN_INITIAL_PASSWORD": TEST_ADMIN_PASSWORD,
            # 测试客户端默认按管理端口构造，保证管理路由被挂载；
            # 需要验证普通端口隔离的用例可用 ACCESS_MODE=public 覆盖。
            "ACCESS_MODE": "admin",
            # 绝大多数用例依赖"已有管理员可登录"；初始化引导另有专门用例关闭它。
            "AUTO_CREATE_ADMIN": "true",
        }
        env.update({k.upper(): str(v) for k, v in overrides.items()})
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()
        return Settings()

    yield _factory
    get_settings.cache_clear()


@pytest.fixture()
def client(make_settings, monkeypatch: pytest.MonkeyPatch) -> Iterable[TestClient]:
    """基于示例数据源的 TestClient（离线、确定性）。"""
    make_settings()
    import app.main as main_module

    application = main_module.create_app()
    with TestClient(application) as c:
        yield c


@pytest.fixture()
def client_factory(make_settings, monkeypatch: pytest.MonkeyPatch):
    """工厂夹具：注入自定义 provider 列表的 TestClient。

    Example:
        >>> def test_x(client_factory):  # doctest: +SKIP
        ...     with client_factory([FakeProvider(rows=...)]) as c:
        ...         ...
    """

    def _factory(providers: list, **settings_overrides) -> TestClient:
        settings = make_settings(**settings_overrides)
        import app.main as main_module

        def _make_container(_settings: Settings) -> Container:
            """用指定 provider 列表构造容器，并让各服务共享同一注册表。"""
            registry = ProviderRegistry(_settings, providers=providers)
            container = Container(_settings, registry=registry)
            container.search_service.registry = registry
            container.chart_service.registry = registry
            return container

        monkeypatch.setattr(main_module, "Container", _make_container)
        return TestClient(main_module.create_app())

    return _factory


def unwrap(response) -> dict:
    """断言响应为成功信封并返回 data 段。

    Args:
        response: httpx 响应对象。

    Returns:
        ``data`` 字段。

    Raises:
        AssertionError: 响应不是成功信封。
    """
    body = response.json()
    assert body.get("code") == "OK", f"预期成功，实际: {body}"
    assert "requestId" in body and body["requestId"]
    return body["data"]


__all__ = [
    "FakeProvider",
    "build_rows",
    "TEST_CLIENT_ID",
    "unwrap",
]
