import logging
from decimal import Decimal

import click

from kavzi_trader.api.binance.client import BinanceClient
from kavzi_trader.api.binance.constants import KLINE_INTERVALS
from kavzi_trader.api.binance.symbol_filters_loader import FuturesSymbolFiltersLoader
from kavzi_trader.api.binance.websocket.client import BinanceWebsocketClient
from kavzi_trader.api.exchange_client import ExchangeClient
from kavzi_trader.brain.agent.analyst import AnalystAgent
from kavzi_trader.brain.agent.factory import AgentFactory
from kavzi_trader.brain.agent.router import AgentRouter
from kavzi_trader.brain.agent.trader import TraderAgent
from kavzi_trader.brain.context.builder import ContextBuilder
from kavzi_trader.brain.geometry.calculator import TradeGeometryCalculator
from kavzi_trader.brain.prompts.loader import PromptLoader
from kavzi_trader.cli.runtime_services_schema import RuntimeServicesSchema
from kavzi_trader.cli.spine_composition import SpineComposer
from kavzi_trader.cli.strategy_wiring_schema import StrategyWiringSchema
from kavzi_trader.config import CONFIG_DIR, AppConfig
from kavzi_trader.events.store import RedisEventStore
from kavzi_trader.external.cache import ExternalDataCache
from kavzi_trader.external.loop import ExternalSentimentLoop
from kavzi_trader.external.sources import build_enabled_sources
from kavzi_trader.external.synthesizer import SentimentSynthesizer
from kavzi_trader.indicators.calculator import TechnicalIndicatorCalculator
from kavzi_trader.infra.redis_client import RedisStateClient
from kavzi_trader.orchestrator.loops.decision_publisher import DecisionPublisher
from kavzi_trader.orchestrator.loops.execution import ExecutionLoop
from kavzi_trader.orchestrator.loops.ingest import DataIngestLoop
from kavzi_trader.orchestrator.loops.llm_pipeline_plugin import LlmPipelinePlugin
from kavzi_trader.orchestrator.loops.order_flow import OrderFlowLoop
from kavzi_trader.orchestrator.loops.strategy import StrategyLoop
from kavzi_trader.orchestrator.loops.ui_snapshot import UiSnapshotLoop
from kavzi_trader.orchestrator.orchestrator import TradingOrchestrator
from kavzi_trader.orchestrator.providers.daily_trend_tracker import DailyTrendTracker
from kavzi_trader.orchestrator.providers.live_dependencies_provider import (
    LiveDependenciesProvider,
)
from kavzi_trader.orchestrator.providers.live_order_flow_fetcher import (
    LiveOrderFlowFetcher,
)
from kavzi_trader.orchestrator.providers.live_stream_manager import LiveStreamManager
from kavzi_trader.orchestrator.providers.market_data_cache import MarketDataCache
from kavzi_trader.order_flow.calculator import OrderFlowCalculator
from kavzi_trader.paper.bar_fills import liquidation_price
from kavzi_trader.paper.costs_schema import PaperCostsSchema
from kavzi_trader.paper.exchange import PaperExchangeClient
from kavzi_trader.paper.mode import TradingMode
from kavzi_trader.paper.state_initializer import PaperStateInitializer
from kavzi_trader.spine.filters.chain import PreTradeFilterChain
from kavzi_trader.spine.filters.confluence import ConfluenceCalculator
from kavzi_trader.spine.filters.fear_greed_gate import FearGreedGateFilter
from kavzi_trader.spine.filters.scout import ScoutFilter
from kavzi_trader.spine.precision.symbol_precision import SymbolPrecision
from kavzi_trader.spine.risk.regime_policy import RegimePolicy
from kavzi_trader.spine.risk.symbol_tier_registry import SymbolTierRegistry
from kavzi_trader.spine.risk.volatility import VolatilityRegimeDetector
from kavzi_trader.spine.state.manager import StateManager
from kavzi_trader.strategies.trend.daily_bar_source import DailyBarSource
from kavzi_trader.strategies.trend.hourly_variance_store import HourlyVarianceStore
from kavzi_trader.strategies.trend.intraday_bar_source import IntradayBarSource
from kavzi_trader.strategies.trend.minute_variance_source import MinuteVarianceSource
from kavzi_trader.strategies.trend.shadow_gate_runner import ShadowGateRunner
from kavzi_trader.strategies.trend.trend_entry_gate import TrendEntryGate
from kavzi_trader.strategies.trend.trend_following_config import DAILY_CHECK_HOURS
from kavzi_trader.strategies.trend.trend_following_plugin import TrendFollowingPlugin
from kavzi_trader.strategies.trend.trend_gate_log import TrendGateLog
from kavzi_trader.strategies.trend.trend_state_store import TrendStateStore
from kavzi_trader.strategies.trend.vol_spike_monitor import VolSpikeMonitor
from kavzi_trader.ui.recorder import UiEventRecorder
from kavzi_trader.ui.redis_publisher import RedisUiPublisher

logger = logging.getLogger(__name__)


def load_tier_registry() -> SymbolTierRegistry:
    return SymbolTierRegistry.from_yaml(CONFIG_DIR / "tiers.yaml")


def build_agent_source(app_config: AppConfig) -> AgentFactory:
    missing = [
        provider.value
        for provider in app_config.brain_providers()
        if not app_config.brain.api_key_for(provider).get_secret_value()
    ]
    if missing:
        raise click.UsageError(
            f"No API key for provider(s) {', '.join(missing)}; "
            "set KT_ANTHROPIC_API_KEY (or KT_OPENROUTER_API_KEY)"
        )
    registry = load_tier_registry()
    return AgentFactory(
        app_config.brain,
        PromptLoader(),
        risk_config=app_config.risk,
        tier_registry=registry,
    )


def build_exchange(app_config: AppConfig) -> BinanceClient:
    return BinanceClient(
        api_key=app_config.api.binance.api_key.get_secret_value(),
        api_secret=app_config.api.binance.api_secret.get_secret_value(),
    )


def build_state_manager(
    app_config: AppConfig,
    exchange_client: ExchangeClient,
) -> StateManager:
    """The caller owns ``exchange_client`` and closes it."""
    return StateManager(
        redis_client=RedisStateClient(app_config.redis),
        exchange_client=exchange_client,
    )


class OrchestratorComposer:
    """Wires the live or paper trading orchestrator, one subsystem per method."""

    def __init__(
        self,
        app_config: AppConfig,
        paper: bool = False,
        paper_balance: float | None = None,
    ) -> None:
        self._config = self._with_trend_leverage(app_config)
        self._is_paper = paper
        self._paper_balance = paper_balance
        self._tier_registry = load_tier_registry()
        self._regime_policy = RegimePolicy(
            app_config.risk,
            app_config.scout.extreme_allowed_patterns,
        )
        self._volatility_detector = VolatilityRegimeDetector(
            app_config.risk,
            self._regime_policy,
        )
        self._spine = SpineComposer(
            self._config,
            self._tier_registry,
            self._volatility_detector,
        )

    async def compose(self) -> TradingOrchestrator:
        config = self._config
        mode = "PAPER mode " if self._is_paper else ""
        logger.info(
            "Starting orchestrator in %sfor symbols=%s interval=%s",
            mode,
            config.trading.symbols,
            config.trading.interval,
        )
        self._validate_strategy()
        if self._is_paper:
            config.validate_for_paper_trading()
        else:
            config.validate_for_trading()

        exchange = self._create_exchange()
        await self._init_futures(exchange)
        precision = await self._load_precision()
        services = await self._create_services(exchange)
        cache = await self._create_market_data_cache(exchange)

        ws_client = self._create_ws_client()
        stream_manager = LiveStreamManager(
            ws_client=ws_client,
            cache=cache,
            symbols=config.trading.symbols,
            interval=config.trading.interval,
        )
        ws_client.set_on_error(stream_manager.handle_ws_error)

        engine = self._spine.create_engine(services, precision)
        services.state_manager.set_protective_order_placer(engine.protective_orders)
        wiring = self._create_strategy_wiring(exchange, services, cache)

        logger.info("Assembling orchestrator with all loops")
        return TradingOrchestrator(
            config=config.orchestrator,
            state_manager=services.state_manager,
            ingest_loop=DataIngestLoop(stream_manager),
            order_flow_loop=self._create_order_flow_loop(exchange, cache),
            reasoning_loop=wiring.loop,
            execution_loop=ExecutionLoop(
                redis_client=services.redis_client,
                engine=engine,
                state_manager=services.state_manager,
                ui_recorder=services.ui_recorder,
            ),
            position_loop=self._spine.create_position_loop(services, cache, precision),
            ui_snapshot_loop=(
                UiSnapshotLoop(
                    recorder=services.ui_recorder,
                    state_manager=services.state_manager,
                    market_data=cache,
                    symbols=config.trading.symbols,
                    config=config.ui,
                )
                if services.ui_recorder is not None
                else None
            ),
            is_paper=self._is_paper,
            external_sentiment_loop=wiring.external_loop,
            shutdown_hooks={
                "websocket": ws_client.stop,
                "exchange": exchange.close,
                "redis": services.redis_client.close,
            },
        )

    def _validate_strategy(self) -> None:
        """Refuses a trend_following setup that could trade for real or lose state."""
        config = self._config
        if config.strategy.active != "trend_following":
            return
        trend = config.strategy.trend_following
        errors: list[str] = []
        if config.paper.mode != TradingMode.PAPER or not self._is_paper:
            errors.append(
                "trend_following is paper-only: set paper.mode to PAPER and "
                "start with --paper"
            )
        if config.paper.reset_on_start:
            errors.append(
                "trend_following needs persistence: set paper.reset_on_start to false"
            )
        missing = sorted(set(trend.symbols) - set(config.trading.symbols))
        if missing:
            errors.append(f"strategy.trend_following.symbols not in trading: {missing}")
        errors.extend(self._trend_leverage_errors())
        if errors:
            raise ValueError(
                "Strategy configuration errors:\n  - " + "\n  - ".join(errors)
            )
        self._warn_small_notional()

    @staticmethod
    def _with_trend_leverage(config: AppConfig) -> AppConfig:
        """Gives trend legs their own leverage in the one map every reader uses."""
        if config.strategy.active != "trend_following":
            return config
        trend = config.strategy.trend_following
        overrides = dict.fromkeys(trend.symbols, trend.leverage)
        futures = config.futures.model_copy(
            update={"symbol_leverage": {**config.futures.symbol_leverage, **overrides}}
        )
        return config.model_copy(update={"futures": futures})

    def _trend_leverage_errors(self) -> list[str]:
        trend = self._config.strategy.trend_following
        errors: list[str] = []
        if trend.leverage < trend.max_leverage:
            errors.append(
                f"trend_following.leverage {trend.leverage} cannot margin a book "
                f"at max_leverage {trend.max_leverage}"
            )
        liq = liquidation_price(
            "LONG",
            Decimal(1),
            trend.leverage,
            self._paper_costs().maintenance_margin_rate,
        )
        # The backtest assumes a leg survives until the disaster stop or the signal.
        if 1 - liq <= trend.disaster_stop_pct:
            errors.append(
                f"trend_following.leverage {trend.leverage} liquidates a leg "
                f"{1 - liq:.1%} below entry, before the "
                f"{trend.disaster_stop_pct:.0%} disaster stop"
            )
        return errors

    def _paper_costs(self) -> PaperCostsSchema:
        # Live paper charges the configured rate on every fill, maker or taker.
        return PaperCostsSchema(
            taker_fee_rate=self._config.paper.commission_rate,
            maker_fee_rate=self._config.paper.commission_rate,
        )

    def _warn_small_notional(self) -> None:
        trend = self._config.strategy.trend_following
        typical = Decimal(str(trend.annual_vol_target)) / len(trend.symbols)
        notional = self._paper_balance_usdt() * typical
        floor = self._config.risk.min_position_notional_usd
        if notional < floor:
            logger.warning(
                "Typical trend leg %s USDT is below min notional %s; "
                "rebalances will be skipped",
                notional,
                floor,
            )

    def _create_strategy_wiring(
        self,
        exchange: ExchangeClient,
        services: RuntimeServicesSchema,
        cache: MarketDataCache,
    ) -> StrategyWiringSchema:
        if self._config.strategy.active == "trend_following":
            return self._create_trend_wiring(exchange, services)
        return self._create_llm_wiring(exchange, services, cache)

    def _create_trend_wiring(
        self, exchange: ExchangeClient, services: RuntimeServicesSchema
    ) -> StrategyWiringSchema:
        trend = self._config.strategy.trend_following
        gate = self._create_shadow_gate() if trend.gate.enabled else None
        spikes = (
            VolSpikeMonitor(
                trend.vol_spike,
                MinuteVarianceSource(exchange),
                HourlyVarianceStore(services.redis_client),
            )
            if trend.vol_spike.enabled
            else None
        )
        plugin = TrendFollowingPlugin(
            trend,
            DailyBarSource(exchange),
            TrendStateStore(services.redis_client),
            reviewer=(
                None
                if gate is None
                else ShadowGateRunner(
                    gate, TrendGateLog(trend.gate.log_path), services.ui_recorder
                )
            ),
            reporter=services.ui_recorder,
            spikes=spikes,
            intraday=(
                None
                if trend.check_hours == DAILY_CHECK_HOURS
                else IntradayBarSource(exchange, trend.check_hours)
            ),
        )
        loop = StrategyLoop(
            plugin=plugin,
            publisher=DecisionPublisher(services.redis_client),
            state_manager=services.state_manager,
        )
        return StrategyWiringSchema(loop=loop)

    def _create_shadow_gate(self) -> TrendEntryGate:
        gate_config = self._config.strategy.trend_following.gate
        prompt_loader = PromptLoader()
        factory = AgentFactory(
            self._config.brain,
            prompt_loader,
            risk_config=self._config.risk,
            tier_registry=self._tier_registry,
        )
        logger.info("Shadow trend gate on, logging to %s", gate_config.log_path)
        return TrendEntryGate(
            factory.create_trend_gate_agent(),
            prompt_loader,
            gate_config,
            factory.trend_gate_system_prompt(),
        )

    def _create_llm_wiring(
        self,
        exchange: ExchangeClient,
        services: RuntimeServicesSchema,
        cache: MarketDataCache,
    ) -> StrategyWiringSchema:
        config = self._config
        prompt_loader = PromptLoader()
        factory = AgentFactory(
            config.brain,
            prompt_loader,
            risk_config=config.risk,
            tier_registry=self._tier_registry,
        )
        external_cache = self._create_external_cache()
        external_loop = self._create_external_loop(
            external_cache, factory, prompt_loader
        )
        fgi_gate = (
            FearGreedGateFilter(external_cache, config.filters)
            if external_cache is not None
            else None
        )
        deps_provider = LiveDependenciesProvider(
            cache=cache,
            confluence_calculator=ConfluenceCalculator(),
            volatility_detector=self._volatility_detector,
            state_manager=services.state_manager,
            timeframe=config.trading.interval,
            futures_config=config.futures,
            external_cache=external_cache,
            tier_registry=self._tier_registry,
            trend_tracker=self._create_trend_tracker(exchange, services),
        )
        router = self._create_router(factory, prompt_loader, fgi_gate)
        loop = self._create_reasoning_loop(
            services,
            router,
            deps_provider,
            self._spine.create_filter_chain(fgi_gate),
        )
        return StrategyWiringSchema(loop=loop, external_loop=external_loop)

    def _create_trend_tracker(
        self, exchange: ExchangeClient, services: RuntimeServicesSchema
    ) -> DailyTrendTracker:
        # The Brain reads the same channel and check cadence the trend rule uses.
        trend = self._config.strategy.trend_following
        return DailyTrendTracker(
            DailyBarSource(exchange),
            (
                None
                if trend.check_hours == DAILY_CHECK_HOURS
                else IntradayBarSource(exchange, trend.check_hours)
            ),
            lookback=min(trend.lookbacks),
            check_hours=trend.check_hours,
            reporter=services.ui_recorder,
        )

    def _paper_balance_usdt(self) -> Decimal:
        if self._paper_balance is not None:
            return Decimal(str(self._paper_balance))
        return self._config.paper.initial_balance_usdt

    def _create_exchange(self) -> ExchangeClient:
        if not self._is_paper:
            return build_exchange(self._config)
        balance = self._paper_balance_usdt()
        exchange = PaperExchangeClient(
            initial_balance_usdt=balance,
            costs=self._paper_costs(),
        )
        logger.info("Paper exchange created: balance=%s USDT", balance)
        return exchange

    async def _init_futures(self, exchange: ExchangeClient) -> None:
        futures = self._config.futures
        logger.info("Initialising futures leverage and margin type")
        for symbol in self._config.trading.symbols:
            leverage = futures.symbol_leverage.get(symbol, futures.default_leverage)
            await exchange.futures_change_leverage(symbol, leverage)
            await exchange.futures_change_margin_type(symbol, futures.margin_type)
        logger.info(
            "Futures initialised: default_leverage=%sx margin_type=%s",
            futures.default_leverage,
            futures.margin_type,
        )

    async def _load_precision(self) -> SymbolPrecision:
        """Fetch symbol filters once; a failure aborts startup, not trading."""
        # exchangeInfo is public, so paper mode needs no API keys for it.
        client = BinanceClient()
        try:
            filters = await FuturesSymbolFiltersLoader(client).load(
                self._config.trading.symbols,
            )
        finally:
            await client.close()
        return SymbolPrecision(filters)

    async def _create_services(self, exchange: ExchangeClient) -> RuntimeServicesSchema:
        logger.info("Building state manager and exchange client")
        state_manager = build_state_manager(self._config, exchange)

        logger.info("Connecting to Redis")
        redis_client = RedisStateClient(self._config.redis)
        await redis_client.connect()

        if isinstance(exchange, PaperExchangeClient):
            await state_manager.connect()
            await PaperStateInitializer().initialize(
                exchange,
                state_manager,
                balance_usdt=self._paper_balance_usdt(),
                reset_on_start=self._config.paper.reset_on_start,
            )

        ui_recorder = await self._create_ui_recorder(state_manager, redis_client)
        return RuntimeServicesSchema.model_validate(
            {
                "exchange": exchange,
                "state_manager": state_manager,
                "redis_client": redis_client,
                "event_store": RedisEventStore(redis_client, self._config.events),
                "ui_recorder": ui_recorder,
            },
        )

    async def _create_ui_recorder(
        self,
        state_manager: StateManager,
        redis_client: RedisStateClient,
    ) -> UiEventRecorder | None:
        if not self._config.ui.enabled:
            return None
        await state_manager.connect()
        account = await state_manager.get_account_state()
        initial_balance = (
            account.total_balance_usdt if account is not None else Decimal(1000)
        )
        logger.info(
            "Publishing dashboard events, initial_balance=%s USDT",
            initial_balance,
        )
        return UiEventRecorder(
            RedisUiPublisher(redis_client.client, self._config.ui),
            initial_balance_usdt=initial_balance,
            is_paper=self._is_paper,
        )

    async def _create_market_data_cache(
        self, exchange: ExchangeClient
    ) -> MarketDataCache:
        trading = self._config.trading
        logger.info(
            "Initialising market data cache for %d symbols (REST backfill)",
            len(trading.symbols),
        )
        cache = MarketDataCache(
            symbols=trading.symbols,
            indicator_calculator=TechnicalIndicatorCalculator(),
            max_candles=trading.history_candles,
        )
        await cache.initialize(exchange, trading.interval)
        logger.info("Market data cache initialised")
        return cache

    def _create_ws_client(self) -> BinanceWebsocketClient:
        logger.info("Creating WebSocket client and stream manager")
        if self._is_paper:
            return BinanceWebsocketClient(api_key=None, api_secret=None)
        binance = self._config.api.binance
        return BinanceWebsocketClient(
            api_key=binance.api_key.get_secret_value(),
            api_secret=binance.api_secret.get_secret_value(),
        )

    def _create_order_flow_loop(
        self,
        exchange: ExchangeClient,
        cache: MarketDataCache,
    ) -> OrderFlowLoop:
        fetcher = LiveOrderFlowFetcher(
            exchange=exchange,
            cache=cache,
            calculator=OrderFlowCalculator(
                interval_minutes=KLINE_INTERVALS[self._config.trading.interval] // 60,
            ),
            symbols=self._config.trading.symbols,
        )
        return OrderFlowLoop(
            fetcher,
            interval_s=self._config.orchestrator.order_flow_fetch_interval_s,
        )

    def _create_external_cache(self) -> ExternalDataCache | None:
        if not self._config.external_sources.enabled:
            return None
        return ExternalDataCache()

    def _create_external_loop(
        self,
        external_cache: ExternalDataCache | None,
        factory: AgentFactory,
        prompt_loader: PromptLoader,
    ) -> ExternalSentimentLoop | None:
        external = self._config.external_sources
        if external_cache is None:
            return None
        sources = build_enabled_sources(external)
        if not sources:
            return None
        synthesizer = None
        synth_key = self._config.brain.api_key_for(external.synthesizer.provider)
        if external.synthesizer.enabled and synth_key.get_secret_value():
            synthesizer = SentimentSynthesizer(
                factory.create_synthesizer_agent(external.synthesizer),
                prompt_loader,
            )
        logger.info("External sources enabled: %s", [s.name for s in sources])
        return ExternalSentimentLoop(
            sources=sources,
            synthesizer=synthesizer,
            cache=external_cache,
            interval_s=external.run_interval_s,
            circuit_breaker_config=external.circuit_breaker,
        )

    def _create_router(
        self,
        factory: AgentFactory,
        prompt_loader: PromptLoader,
        fgi_gate: FearGreedGateFilter | None,
    ) -> AgentRouter:
        logger.info(
            "Creating brain agents (Analyst via %s, Trader via %s); "
            "Scout is algorithmic",
            self._config.brain.analyst.provider,
            self._config.brain.trader.provider,
        )
        context_builder = ContextBuilder()
        router = AgentRouter(
            ScoutFilter(self._config.scout, self._regime_policy),
            AnalystAgent(
                factory.create_analyst_agent(), prompt_loader, context_builder
            ),
            TraderAgent(factory.create_trader_agent(), prompt_loader, context_builder),
            geometry_calculator=TradeGeometryCalculator(self._config.risk),
            confluence_override=fgi_gate,
            analyst_concurrency_limit=self._config.brain.analyst_concurrency_limit,
        )
        logger.info("Brain agents created")
        return router

    def _create_reasoning_loop(
        self,
        services: RuntimeServicesSchema,
        router: AgentRouter,
        deps_provider: LiveDependenciesProvider,
        filter_chain: PreTradeFilterChain,
    ) -> StrategyLoop:
        plugin = LlmPipelinePlugin(
            symbols=self._config.trading.symbols,
            router=router,
            deps_provider=deps_provider,
            interval_s=self._config.orchestrator.reasoning_interval_s,
            ui_recorder=services.ui_recorder,
            filter_chain=filter_chain,
            position_management=self._config.position_management,
            trend_tracker=deps_provider.trend_tracker,
        )
        return StrategyLoop(
            plugin=plugin,
            publisher=DecisionPublisher(services.redis_client),
            state_manager=services.state_manager,
        )
