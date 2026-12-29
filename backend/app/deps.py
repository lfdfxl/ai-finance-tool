"""依赖注入容器。

用途: 集中构造并持有进程级单例（数据库、数据源注册表、各业务服务），
      并通过 FastAPI 依赖函数向下层提供。
模块: deps
作者: WorkBuddy
创建/更新/update: 2026-09-15
依赖: fastapi, app.config, app.db.session, app.datasource.registry
"""

from __future__ import annotations

from typing import Iterator, Optional

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.datasource.fund import FundDataProvider
from app.datasource.dividend import DividendDataProvider
from app.datasource.finance import FinanceDataProvider
from app.datasource.rate import RateDataProvider
from app.datasource.index import IndexDataProvider
from app.datasource.index_valuation import IndexValuationDataSource
from app.datasource.treasury import TreasuryYieldDataSource
from app.datasource.market import MarketDataProvider
from app.datasource.peer import PeerDataProvider
from app.datasource.registry import ProviderRegistry
from app.datasource.sector import SectorDataSource
from app.datasource.turnover import TurnoverDataProvider
from app.db.session import Database
from app.service.access_service import AccessService
from app.service.chart_service import ChartService
from app.service.compare_service import FundCompareService
from app.service.db_admin_service import DbAdminService
from app.service.backup_service import BackupService
from app.service.config_snapshot import ConfigSnapshotService
from app.service.setup_service import SetupService
from app.service.dca_service import DcaService
from app.service.dividend_service import DividendService
from app.service.finance_service import FinanceService
from app.service.fund_service import FundService
from app.service.history_service import SearchHistoryService
from app.service.market_service import MarketService
from app.service.index_position_service import IndexPositionService
from app.service.peer_service import PeerService
from app.service.search_service import SearchService
from app.service.sector_service import SectorService
from app.service.ai_gateway import AiGateway
from app.service.ai_provider_service import AiProviderService
from app.service.vip_service import VipService


class Container:
    """进程级依赖容器。

    在 FastAPI lifespan 启动阶段构造，关闭阶段释放。

    Attributes:
        settings: 配置。
        db: 数据库容器。
        registry: 数据源注册表。
        search_service: 搜索服务。
        history_service: 搜索历史服务。
        chart_service: 图表服务。
        peer_provider: 同业对比数据源（腾讯行情 + 东财 F10）。
        peer_service: 同业对比服务。
        fund_provider: 基金数据源（天天基金公开接口）。
        fund_service: 基金搜索与净值走势服务。
        index_provider: 参考指数日线数据源（智能定投用）。
        dca_service: 模拟定投回测服务。
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        database: Optional[Database] = None,
        registry: Optional[ProviderRegistry] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.db = database or Database(self.settings)
        self.registry = registry or ProviderRegistry(self.settings)
        self.access_service = AccessService(self.settings)
        self.ai_gateway = AiGateway(timeout=self.settings.ai_upstream_timeout_seconds)
        self.ai_provider_service = AiProviderService(self.settings, self.ai_gateway)
        self.vip_service = VipService(self.settings, self.ai_gateway, self.ai_provider_service)
        self.search_service = SearchService(self.registry)
        self.history_service = SearchHistoryService(self.settings.search_history_limit)
        self.chart_service = ChartService(self.registry, self.settings)
        self.peer_provider = PeerDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.peer_service = PeerService(self.peer_provider)
        self.fund_provider = FundDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.fund_service = FundService(self.fund_provider)
        self.index_provider = IndexDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.dca_service = DcaService(self.fund_service, self.index_provider)
        self.compare_service = FundCompareService(self.fund_service, self.index_provider)
        # 大盘数据：当日快照 + 分时 + 近 N 日日线，进程内短缓存，不落库
        self.market_provider = MarketDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        # 量能序列：同花顺按年取（带成交量/成交额），逐日落 daily_ohlcv
        self.turnover_provider = TurnoverDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.market_service = MarketService(self.market_provider, self.turnover_provider)
        # 指数位置：中证 PE 历史 + 当日 PB/股息率快照 + 东财 10 年国债收益率
        self.index_valuation_provider = IndexValuationDataSource(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.treasury_provider = TreasuryYieldDataSource(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.index_position_service = IndexPositionService(
            self.index_valuation_provider, self.treasury_provider
        )
        # 板块：同花顺行业指数 + 东财全市场个股估值聚合（大盘模块的二级视图）
        self.sector_provider = SectorDataSource(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.sector_service = SectorService(
            self.sector_provider, self.turnover_provider, self.chart_service
        )
        self.finance_provider = FinanceDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.finance_service = FinanceService(self.finance_provider)
        self.dividend_provider = DividendDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.rate_provider = RateDataProvider(
            timeout=self.settings.http_timeout_seconds,
            max_retries=self.settings.http_max_retries,
        )
        self.dividend_service = DividendService(
            self.chart_service, self.dividend_provider, self.rate_provider, self.registry
        )
        # 数据库连接管理（只在管理端口暴露路由；服务本身不连库，只负责读/测/写配置）
        self.db_admin_service = DbAdminService()
        # 配置导出/导入与自动备份（管理端口才挂路由；服务本身两种模式都可构造）
        self.setup_service = SetupService(self.settings)
        self.config_snapshot_service = ConfigSnapshotService(self.settings)
        self.backup_service = BackupService(self.settings, self.db, self.config_snapshot_service)

    def close(self) -> None:
        """释放资源。"""
        self.registry.close()
        self.ai_gateway.close()
        self.peer_provider.close()
        self.fund_provider.close()
        self.index_provider.close()
        self.market_provider.close()
        self.turnover_provider.close()
        self.sector_provider.close()
        self.index_valuation_provider.close()
        self.treasury_provider.close()
        self.finance_provider.close()
        self.dividend_provider.close()
        self.rate_provider.close()
        self.db.dispose()


def get_container(request: Request) -> Container:
    """从应用状态取出容器。

    Args:
        request: FastAPI 请求对象。

    Returns:
        Container 实例。
    """
    return request.app.state.container


def get_session(request: Request) -> Iterator[Session]:
    """每请求一个会话，自动提交/回滚/关闭。

    写操作在请求级别构成一个事务：正常结束提交，异常回滚。

    Args:
        request: FastAPI 请求对象。

    Yields:
        Session: ORM 会话。

    Example:
        >>> def endpoint(session: Session = Depends(get_session)): ...  # doctest: +SKIP
    """
    container: Container = request.app.state.container
    session = container.db.session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_request_id(request: Request) -> str:
    """取出当前请求的 requestId。"""
    return getattr(request.state, "request_id", "-")


def is_admin_mode(request: Request) -> bool:
    """当前进程是否运行在管理端口（ACCESS_MODE=admin）。"""
    return getattr(request.app.state, "access_mode", "public") == "admin"


def bearer_token(request: Request) -> Optional[str]:
    """取出 Bearer 令牌。

    双端口隔离的关键：普通端口（8848）**永远忽略**客户端送来的令牌，
    无论请求头里带什么，都按匿名 USER 处理。这样即使有人拿到了管理员
    令牌，也无法在普通端口越权；管理接口只存在于 8849 端口。
    """
    if not is_admin_mode(request):
        return None
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def require_module(module_key: str, feature_key: Optional[str] = None):
    """生成模块/功能访问校验依赖，挂到数据接口上。

    管理员凭令牌可绕过模块权限（仅限管理端口）；功能开关对所有人一致
    （含管理员），避免管理员在后台关掉某功能后自己还能继续调用。
    """

    def _check(request: Request, session: Session = Depends(get_session)) -> None:
        svc = request.app.state.container.access_service
        user = svc.current(session, bearer_token(request))
        svc.check_access(session, user.role if user else "USER", module_key)
        if feature_key:
            svc.check_feature(session, feature_key)

    return _check
