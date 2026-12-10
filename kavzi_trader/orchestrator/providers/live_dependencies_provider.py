import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol

from kavzi_trader.brain.schemas.dependencies import (
    AnalystDependenciesSchema,
    TradingDependenciesSchema,
)
from kavzi_trader.domain.algorithm_confluence import DualConfluenceSchema
from kavzi_trader.domain.candlestick import CandlestickSchema
from kavzi_trader.domain.daily_trend import DailyTrendSchema
from kavzi_trader.domain.indicator_schemas import TechnicalIndicatorsSchema
from kavzi_trader.domain.scout_dependencies import ScoutDependenciesSchema
from kavzi_trader.domain.state_schemas import AccountStateSchema, PositionSchema
from kavzi_trader.domain.symbol_tier import SymbolTier
from kavzi_trader.domain.volatility_regime import VolatilityRegime
from kavzi_trader.external.cache import ExternalDataCache
from kavzi_trader.external.schemas import SentimentSummarySchema
from kavzi_trader.indicators.htf import HtfTrendSchema, compute_htf_trend
from kavzi_trader.orchestrator.futures_config import FuturesConfigSchema
from kavzi_trader.orchestrator.providers.analysis_context_schema import (
    AnalysisContextSchema,
)
from kavzi_trader.orchestrator.providers.daily_trend_tracker import DailyTrendTracker
from kavzi_trader.orchestrator.providers.market_data_cache import MarketDataCache
from kavzi_trader.orchestrator.providers.symbol_cycle_snapshot_schema import (
    SymbolCycleSnapshotSchema,
)
from kavzi_trader.order_flow.schemas import OrderFlowSchema
from kavzi_trader.spine.filters.confluence import ConfluenceCalculator
from kavzi_trader.spine.risk.symbol_tier_registry import SymbolTierRegistry
from kavzi_trader.spine.risk.volatility import VolatilityRegimeDetector

logger = logging.getLogger(__name__)


class AccountStateSource(Protocol):
    """Account and position reads the provider needs; StateManager satisfies it."""

    async def get_account_state(self) -> AccountStateSchema | None: ...

    async def get_all_positions(self) -> list[PositionSchema]: ...


# Used when no tier registry is wired in; mirrors the dependency schema defaults.
DEFAULT_SYMBOL_TIER = SymbolTier.TIER_2.value
DEFAULT_TIER_MIN_CONFIDENCE = Decimal("0.70")

SCOUT_CANDLES_COUNT = 50
ANALYSIS_CANDLES_COUNT = 12

# Sentiment staleness threshold: config.yaml external_sources.run_interval_s
# is 300s, so 1800s equals 6 missed cycles before we warn — tolerates transient
# upstream failures without per-cycle log spam.
SENTIMENT_STALE_THRESHOLD_S = 1800


class LiveDependenciesProvider:
    def __init__(
        self,
        cache: MarketDataCache,
        confluence_calculator: ConfluenceCalculator,
        volatility_detector: VolatilityRegimeDetector,
        state_manager: AccountStateSource,
        timeframe: str,
        futures_config: FuturesConfigSchema | None = None,
        external_cache: ExternalDataCache | None = None,
        tier_registry: SymbolTierRegistry | None = None,
        trend_tracker: DailyTrendTracker | None = None,
    ) -> None:
        self._cache = cache
        self._confluence = confluence_calculator
        self._volatility = volatility_detector
        self._state_manager = state_manager
        self._timeframe = timeframe
        self._futures_config = futures_config or FuturesConfigSchema.model_validate({})
        self._external_cache = external_cache
        self._tier_registry = tier_registry
        self._trend_tracker = trend_tracker
        self._cycle_cache: dict[str, SymbolCycleSnapshotSchema] = {}
        self._cycle_account_state: AccountStateSchema | None = None
        self._cycle_positions: list[PositionSchema] | None = None

    def _get_leverage(self, symbol: str) -> int:
        configured = self._futures_config.symbol_leverage.get(
            symbol, self._futures_config.default_leverage
        )
        if self._tier_registry is not None:
            tier_config = self._tier_registry.get_config(symbol)
            return min(configured, tier_config.max_leverage)
        return configured

    @property
    def trend_tracker(self) -> DailyTrendTracker | None:
        return self._trend_tracker

    def clear_cycle_cache(self) -> None:
        self._cycle_cache.clear()
        self._cycle_account_state = None
        self._cycle_positions = None

    def _snapshot(self, symbol: str) -> SymbolCycleSnapshotSchema:
        snapshot = self._cycle_cache.get(symbol)
        if snapshot is None:
            snapshot = SymbolCycleSnapshotSchema()
            self._cycle_cache[symbol] = snapshot
        return snapshot

    def _recent_candles(
        self,
        symbol: str,
        count: int = SCOUT_CANDLES_COUNT,
    ) -> list[CandlestickSchema]:
        candles = self._cache.get_candles(symbol)
        return candles[-count:]

    def _detect_side(self, symbol: str) -> Literal["LONG", "SHORT"]:
        indicators = self._cache.get_indicators(symbol)
        if indicators is None:
            return "LONG"
        if indicators.ema_20 is not None and indicators.ema_50 is not None:
            return "LONG" if indicators.ema_20 > indicators.ema_50 else "SHORT"
        return "LONG"

    def _evaluate_dual_confluence(
        self,
        symbol: str,
        candle: CandlestickSchema,
        indicators: TechnicalIndicatorsSchema,
        order_flow: OrderFlowSchema | None,
        daily_trend: DailyTrendSchema | None,
    ) -> DualConfluenceSchema:
        detected_side = self._detect_side(symbol)
        dual = self._confluence.evaluate_both(
            detected_side,
            candle,
            indicators,
            order_flow,
            daily_trend,
        )
        logger.debug(
            "Dual confluence for %s: detected_side=%s long=%d/%d short=%d/%d",
            symbol,
            detected_side,
            dual.long.score,
            dual.long.available_signals,
            dual.short.score,
            dual.short.available_signals,
        )
        return dual

    def _get_regime(self, symbol: str) -> VolatilityRegime:
        snapshot = self._snapshot(symbol)
        if snapshot.regime is not None:
            return snapshot.regime
        indicators = self._cache.get_indicators(symbol)
        atr_history = self._cache.get_atr_history(symbol)
        current_atr = (indicators.atr_14 if indicators else None) or Decimal(0)
        result = self._volatility.detect_regime(current_atr, atr_history)
        snapshot.regime = result.regime
        return result.regime

    def indicators_available(self, symbol: str) -> bool:
        """Check whether indicators have been computed for *symbol*."""
        return self._cache.get_indicators(symbol) is not None

    def _get_symbol_tier(self, symbol: str) -> str:
        if self._tier_registry is None:
            return DEFAULT_SYMBOL_TIER
        return self._tier_registry.get_tier(symbol).value

    def _get_tier_min_confidence(self, symbol: str) -> Decimal:
        if self._tier_registry is None:
            return DEFAULT_TIER_MIN_CONFIDENCE
        return self._tier_registry.get_config(symbol).min_confidence

    async def get_scout(self, symbol: str) -> ScoutDependenciesSchema:
        indicators = self._cache.get_indicators(symbol)
        if indicators is None:
            msg = f"Indicators not yet available for {symbol}"
            raise RuntimeError(msg)

        return ScoutDependenciesSchema(
            symbol=symbol,
            current_price=self._cache.get_current_price(symbol),
            timeframe=self._timeframe,
            recent_candles=self._recent_candles(symbol),
            indicators=indicators,
            volatility_regime=self._get_regime(symbol),
            symbol_tier=self._get_symbol_tier(symbol),
            atr_pct_history=self._cache.get_atr_pct_history(symbol),
        )

    async def _get_daily_trend(self, symbol: str) -> DailyTrendSchema | None:
        if self._trend_tracker is None:
            return None
        now_ms = int(datetime.now(UTC).timestamp() * 1000)
        return await self._trend_tracker.current(symbol, now_ms)

    def _resolve_analysis_context(
        self, symbol: str, daily_trend: DailyTrendSchema | None
    ) -> AnalysisContextSchema:
        indicators = self._cache.get_indicators(symbol)
        if indicators is None:
            msg = f"Indicators not yet available for {symbol}"
            raise RuntimeError(msg)

        candles = self._cache.get_candles(symbol)
        if not candles:
            msg = f"No candles available for {symbol}"
            raise RuntimeError(msg)

        order_flow = self._cache.get_order_flow(symbol)

        snapshot = self._snapshot(symbol)
        if snapshot.confluence is None:
            snapshot.confluence = self._evaluate_dual_confluence(
                symbol,
                candles[-1],
                indicators,
                order_flow,
                daily_trend,
            )

        return AnalysisContextSchema(
            indicators=indicators,
            candles=candles,
            order_flow=order_flow,
            confluence=snapshot.confluence,
            daily_trend=daily_trend,
        )

    def _get_htf_trend(
        self,
        symbol: str,
        candles: list[CandlestickSchema],
    ) -> HtfTrendSchema:
        """1h trend aggregated from the cached 15m window, cached per cycle."""
        snapshot = self._snapshot(symbol)
        if snapshot.htf_trend is None:
            snapshot.htf_trend = compute_htf_trend(candles)
        return snapshot.htf_trend

    def _get_sentiment(self) -> SentimentSummarySchema | None:
        if self._external_cache is None:
            return None
        summary = self._external_cache.get_sentiment_summary()
        if summary is not None:
            updated_at = self._external_cache.get_sentiment_updated_at()
            if updated_at is not None:
                age_s = (datetime.now(UTC) - updated_at).total_seconds()
                if age_s > SENTIMENT_STALE_THRESHOLD_S:
                    logger.warning(
                        "Sentiment stale by %.0fs (updated_at=%s)",
                        age_s,
                        updated_at.isoformat(),
                        extra={"sentiment_age_s": round(age_s, 1)},
                    )
        return summary

    async def get_analyst(self, symbol: str) -> AnalystDependenciesSchema:
        context = self._resolve_analysis_context(
            symbol, await self._get_daily_trend(symbol)
        )
        candles = context.candles
        return AnalystDependenciesSchema.model_validate(
            {
                "symbol": symbol,
                "current_price": self._cache.get_current_price(symbol),
                "timeframe": self._timeframe,
                "recent_candles": candles[-ANALYSIS_CANDLES_COUNT:],
                "indicators": context.indicators,
                "order_flow": context.order_flow,
                "algorithm_confluence": context.confluence,
                "volatility_regime": self._get_regime(symbol),
                "htf_trend": self._get_htf_trend(symbol, candles),
                "daily_trend": context.daily_trend,
                "leverage": self._get_leverage(symbol),
                "sentiment_summary": self._get_sentiment(),
                "symbol_tier": self._get_symbol_tier(symbol),
                "tier_min_confidence": self._get_tier_min_confidence(symbol),
            }
        )

    async def get_trader(self, symbol: str) -> TradingDependenciesSchema:
        context = self._resolve_analysis_context(
            symbol, await self._get_daily_trend(symbol)
        )
        candles = context.candles
        account_state = await self._get_cached_account_state()
        open_positions = await self._get_cached_positions()

        return TradingDependenciesSchema.model_validate(
            {
                "symbol": symbol,
                "current_price": self._cache.get_current_price(symbol),
                "timeframe": self._timeframe,
                "recent_candles": candles[-ANALYSIS_CANDLES_COUNT:],
                "indicators": context.indicators,
                "order_flow": context.order_flow,
                "algorithm_confluence": context.confluence,
                "volatility_regime": self._get_regime(symbol),
                "htf_trend": self._get_htf_trend(symbol, candles),
                "daily_trend": context.daily_trend,
                "account_state": account_state,
                "open_positions": open_positions,
                "leverage": self._get_leverage(symbol),
                "atr_history": self._cache.get_atr_history(symbol),
                "sentiment_summary": self._get_sentiment(),
                "symbol_tier": self._get_symbol_tier(symbol),
                "tier_min_confidence": self._get_tier_min_confidence(symbol),
            }
        )

    async def _get_cached_account_state(self) -> AccountStateSchema:
        if self._cycle_account_state is None:
            state = await self._state_manager.get_account_state()
            if state is None:
                msg = "Account state not available"
                raise RuntimeError(msg)
            self._cycle_account_state = state
        return self._cycle_account_state

    async def _get_cached_positions(self) -> list[PositionSchema]:
        if self._cycle_positions is None:
            self._cycle_positions = await self._state_manager.get_all_positions()
        return self._cycle_positions
