"""数据源注册表与降级链。

用途: 按配置顺序构造 provider，实现 search / fetch_daily 的自动降级与来源记账。
模块: datasource.registry
作者: WorkBuddy
创建/更新时间: 2026-09-15
依赖: app.config, app.datasource.*

降级语义:
    - ``search``  : 按链顺序尝试，返回首个非空结果；全部失败则抛
      ``DataSourceUnavailableError``。
    - ``fetch_daily``: 按链顺序尝试，返回首个 rows 非空的结果，
      并在 ``warnings`` 中记录被跳过的 provider 及原因（可观测）。
    - 任何情况下都**不会**用低优先级数据源伪造高优先级数据源的来源标识：
      ``ProviderResult.provider`` / ``is_sample`` 反映真实生效者。
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Sequence

from app.config import Settings, get_settings
from app.datasource.base import (
    MarketDataProvider,
    ProviderResult,
    ProviderUnavailableError,
    StockHit,
)
from app.datasource.eastmoney import EastmoneyProvider
from app.datasource.gfskills import GfSkillsProvider
from app.datasource.sample import SampleProvider
from app.domain.enums import Adjust, Market
from app.errors import DataSourceUnavailableError, NoDataError

logger = logging.getLogger(__name__)


class ProviderRegistry:
    """管理 provider 实例与降级顺序。

    Args:
        settings: 配置对象，默认取全局单例。
        providers: 显式注入的 provider 列表（测试用）。给定时忽略配置链。

    Example:
        >>> reg = ProviderRegistry()
        >>> names = [p.name for p in reg.providers()]
        >>> "sample" in names
        True
    """

    def __init__(
        self,
        settings: Optional[Settings] = None,
        providers: Optional[Sequence[MarketDataProvider]] = None,
    ) -> None:
        self.settings = settings or get_settings()
        if providers is not None:
            self._providers: List[MarketDataProvider] = list(providers)
        else:
            self._providers = self._build_chain(self.settings)

    def _build_chain(self, settings: Settings) -> List[MarketDataProvider]:
        """按 ``DATA_PROVIDER_CHAIN`` 构造 provider 实例（懒构造，可用性即时判定）。"""
        factories = {
            "gfskills": lambda: GfSkillsProvider(
                apikey=settings.gf_skills_apikey.get_secret_value(),
                timeout=settings.http_timeout_seconds,
            ),
            "eastmoney": lambda: EastmoneyProvider(
                timeout=settings.http_timeout_seconds,
                max_retries=settings.http_max_retries,
            ),
            "sample": lambda: SampleProvider(),
        }
        chain: list[MarketDataProvider] = []
        for key in settings.provider_chain:
            factory = factories.get(key)
            if factory is None:
                logger.warning("未知的数据源标识已忽略 key=%s", key)
                continue
            if key == "sample" and not settings.allow_sample_data:
                logger.info("示例数据源已被 ALLOW_SAMPLE_DATA=false 关闭")
                continue
            chain.append(factory())
        if not chain:
            logger.error("数据源链为空，强制启用示例数据源兜底")
            chain.append(SampleProvider())
        logger.info("数据源链已装载 chain=%s", [p.name for p in chain])
        return chain

    def providers(self) -> List[MarketDataProvider]:
        """返回已装载的 provider 列表（按优先级）。"""
        return list(self._providers)

    def close(self) -> None:
        """关闭所有 provider 占用的连接池。"""
        for p in self._providers:
            closer = getattr(p, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001
                    logger.debug("关闭 provider 失败 name=%s", getattr(p, "name", "?"))

    # ------------------------------------------------------------------ 搜索

    def search(
        self, keyword: str, market: Optional[Market], limit: int
    ) -> tuple[List[StockHit], List[str], bool]:
        """按降级链执行搜索。

        Args:
            keyword: 关键字。
            market: 市场过滤。
            limit: 返回上限。

        Returns:
            ``(命中列表, 警告列表, 是否有任一数据源真正被调用过)``。
            第三个值用于让上层区分「确实没有这个标的」与
            「数据源全都挂了，无法判断」——两者对应不同错误码。

        Raises:
            DataSourceUnavailableError: 所有 provider 均不可用。
        """
        warnings: list[str] = []
        any_available = False
        for provider in self._providers:
            if not _is_available(provider):
                warnings.append(f"{provider.name}: 不可用（未配置/已停用），已跳过")
                continue
            any_available = True
            try:
                hits = list(provider.search(keyword, market, limit))
            except ProviderUnavailableError as exc:
                warnings.append(f"{provider.name}: {exc}")
                logger.info("搜索降级 name=%s reason=%s", provider.name, exc)
                any_available = False
                continue
            if hits:
                return hits, warnings, True
            warnings.append(f"{provider.name}: 无匹配结果，已尝试下一数据源")
        return [], warnings, any_available

    # ------------------------------------------------------------------ 日频

    def fetch_daily(
        self,
        market: Market,
        code: str,
        name: str,
        start,
        end,
        adjust: Adjust,
    ) -> ProviderResult:
        """按降级链拉取日频序列。

        Args:
            market: 市场。
            code: 证券代码。
            name: 证券简称。
            start: 区间起。
            end: 区间止。
            adjust: 复权方式。

        Returns:
            首个非空结果；若全部不可用则抛异常。

        Raises:
            NoDataError: 所有可用 provider 均**正常响应但区间内无数据**。
            DataSourceUnavailableError: 至少一个 provider 出现真实故障
                （未配置、网络失败、上游限流），且无人能提供数据。
        """
        collected: list[str] = []
        empty_only = True
        any_attempted = False

        for provider in self._providers:
            if not _is_available(provider):
                collected.append(f"{provider.name}: 不可用，已跳过")
                empty_only = False
                continue
            any_attempted = True
            try:
                result = provider.fetch_daily(market, code, name, start, end, adjust)
            except ProviderUnavailableError as exc:
                collected.append(f"{provider.name}: {exc}")
                empty_only = False
                logger.info("取数降级 name=%s reason=%s code=%s", provider.name, exc, code)
                continue
            except Exception as exc:  # noqa: BLE001 - 单个 provider 异常不应中断整链
                collected.append(f"{provider.name}: 内部异常 {type(exc).__name__}")
                empty_only = False
                logger.exception("取数 provider 内部异常 name=%s code=%s", provider.name, code)
                continue
            if result.rows:
                result.warnings = list(result.warnings) + collected
                return result
            collected.append(f"{provider.name}: 区间内无数据")
            logger.info("取数 provider 无数据 name=%s code=%s", provider.name, code)

        detail = {"attempts": collected, "market": market.value, "code": code}
        if any_attempted and empty_only:
            raise NoDataError(
                f"该时间范围内暂无数据（{collected[-1] if collected else '无可用数据源'}）",
                detail=detail,
            )
        raise DataSourceUnavailableError(
            "所有数据源均无法提供该区间的数据，请稍后重试或调整时间范围",
            detail=detail,
        )


def _is_available(provider: MarketDataProvider) -> bool:
    """安全地判断 provider 可用性。"""
    try:
        return bool(provider.available())
    except Exception:  # noqa: BLE001
        return False
