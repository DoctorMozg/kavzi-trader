import asyncio
import unittest.mock
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from unittest.mock import AsyncMock, MagicMock

import pytest

from kavzi_trader.brain.agent.router import PipelineResult
from kavzi_trader.brain.confluence_gates_schema import ConfluenceGatesSchema
from kavzi_trader.brain.confluence_thresholds import (
    CONFLUENCE_ENTER_MIN,
    CONFLUENCE_REJECT_MAX,
    confluence_enter_min_for_regime,
    effective_regime_gate,
)
from kavzi_trader.brain.geometry.schemas import TradeGeometrySchema
from kavzi_trader.brain.schemas.dependencies import (
    AnalystDependenciesSchema,
    TradingDependenciesSchema,
)
from kavzi_trader.commons.sim_clock import SimClock
from kavzi_trader.domain.algorithm_confluence import (
    ALGO_SIGNAL_COUNT,
    AlgorithmConfluenceSchema,
    DualConfluenceSchema,
)
from kavzi_trader.domain.analyst_decision import AnalystDecisionSchema, KeyLevelsSchema
from kavzi_trader.domain.candlestick import CandlestickSchema
from kavzi_trader.domain.decision_message import DecisionMessageSchema
from kavzi_trader.domain.indicator_schemas import TechnicalIndicatorsSchema
from kavzi_trader.domain.scout_decision import ScoutDecisionSchema
from kavzi_trader.domain.scout_dependencies import ScoutDependenciesSchema
from kavzi_trader.domain.state_schemas import (
    AccountStateSchema,
    PositionManagementConfigSchema,
    PositionSchema,
)
from kavzi_trader.domain.trade_decision import TradeDecisionSchema
from kavzi_trader.domain.volatility_regime import VolatilityRegime
from kavzi_trader.orchestrator.loops.decision_publisher import DecisionPublisher
from kavzi_trader.orchestrator.loops.llm_pipeline_plugin import LlmPipelinePlugin
from kavzi_trader.orchestrator.loops.strategy import StrategyLoop
from kavzi_trader.order_flow.schemas import OrderFlowSchema
from kavzi_trader.spine.filters.filter_chain_result_schema import (
    FilterChainResultSchema,
)
from kavzi_trader.spine.filters.filter_result_schema import FilterResultSchema
from kavzi_trader.ui.recorder import UiEventRecorder
from tests.ui.factories import CollectingUiPublisher

# A frozen clock keeps the plugin's and the loop's reads of now identical.
_FROZEN_CLOCK = SimClock(1_000_000)


def _strategy_loop(
    plugin: LlmPipelinePlugin,
    redis_client: AsyncMock,
    state_manager: MagicMock | None = None,
) -> StrategyLoop:
    return StrategyLoop(
        plugin, DecisionPublisher(redis_client), state_manager, clock=_FROZEN_CLOCK
    )


def _gates(regime_gate: int, available_signals: int) -> ConfluenceGatesSchema:
    return ConfluenceGatesSchema.model_validate(
        {"regime_gate": regime_gate, "available_signals": available_signals}
    )


def _full_gates(regime_gate: int) -> ConfluenceGatesSchema:
    return _gates(regime_gate, ALGO_SIGNAL_COUNT)


def _recorder(publisher: CollectingUiPublisher) -> UiEventRecorder:
    return UiEventRecorder(publisher, initial_balance_usdt=Decimal(1000), is_paper=True)


_ANALYST_REASONING = (
    "EMA alignment is bullish with EMA20 above EMA50 above EMA200. RSI at 55 supports"
    " continuation. Volume confirms the breakout. Volatility regime is NORMAL."
)
_TRADER_REASONING = (
    "Agree with Analyst direction LONG. Confluence score 4/6 with EMA alignment and"
    " volume supporting. Entry immediate near current price, ATR stop below key"
    " support, conservative ATR target. R:R meets the minimum threshold."
)

# Geometry the router would compute for the LONG decision below: entry 105,
# 1 ATR stop (95), 2x ATR target (125) → R:R 2.0. Threaded into PipelineResult
# for tests that exercise the enqueue path.
_LONG_GEOMETRY = TradeGeometrySchema(
    entry=Decimal(105),
    stop_loss=Decimal(95),
    take_profit=Decimal(125),
    rr_ratio=Decimal(2),
    sl_atr_multiple=Decimal(5),
    adjustments=[],
)


def _long_trader_decision() -> TradeDecisionSchema:
    """Actionable LONG decision in the structure-based Trader contract."""
    return TradeDecisionSchema(
        action="LONG",
        confidence=0.8,
        reasoning=_TRADER_REASONING,
        entry_tactic="IMMEDIATE",
        entry_level_index=None,
        stop_level_index=None,
        stop_atr_multiplier=Decimal("1.0"),
        target_style="ATR_2X",
    )


def _assert_long_btc_enqueued(redis_client: AsyncMock) -> None:
    redis_client.client.lpush.assert_called_once()
    _queue_key, payload = redis_client.client.lpush.call_args.args
    message = DecisionMessageSchema.model_validate_json(payload)
    assert (message.symbol, message.action) == ("BTCUSDT", "LONG")


class DummyDepsProvider:
    def __init__(self, deps: TradingDependenciesSchema) -> None:
        self._deps = deps

    def indicators_available(self, symbol: str) -> bool:
        return True

    async def get_scout(self, symbol: str) -> ScoutDependenciesSchema:
        return ScoutDependenciesSchema(
            symbol=symbol,
            current_price=self._deps.current_price,
            timeframe=self._deps.timeframe,
            recent_candles=self._deps.recent_candles,
            indicators=self._deps.indicators,
            volatility_regime=self._deps.volatility_regime,
        )

    async def get_analyst(self, symbol: str) -> AnalystDependenciesSchema:
        return AnalystDependenciesSchema(
            symbol=symbol,
            current_price=self._deps.current_price,
            timeframe=self._deps.timeframe,
            recent_candles=self._deps.recent_candles,
            indicators=self._deps.indicators,
            order_flow=self._deps.order_flow,
            algorithm_confluence=self._deps.algorithm_confluence,
            volatility_regime=self._deps.volatility_regime,
        )

    async def get_trader(self, symbol: str) -> TradingDependenciesSchema:
        return self._deps

    def clear_cycle_cache(self) -> None:
        pass


def _build_deps() -> TradingDependenciesSchema:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    candle = CandlestickSchema(
        open_time=now,
        open_price=Decimal(100),
        high_price=Decimal(110),
        low_price=Decimal(95),
        close_price=Decimal(105),
        volume=Decimal(1),
        close_time=now,
        quote_volume=Decimal(1),
        trades_count=1,
        taker_buy_base_volume=Decimal("0.5"),
        taker_buy_quote_volume=Decimal("0.5"),
        interval="15m",
        symbol="BTCUSDT",
    )
    indicators = TechnicalIndicatorsSchema(
        ema_20=Decimal(100),
        ema_50=Decimal(100),
        ema_200=Decimal(100),
        sma_20=Decimal(100),
        rsi_14=Decimal(50),
        macd=None,
        bollinger=None,
        atr_14=Decimal(2),
        volume=None,
        timestamp=now,
    )
    order_flow = OrderFlowSchema(
        symbol="BTCUSDT",
        timestamp=now,
        funding_rate=Decimal("0.0"),
        funding_zscore=Decimal("0.0"),
        next_funding_time=now,
        open_interest=Decimal(1),
        oi_change_1h_percent=Decimal(0),
        oi_change_24h_percent=Decimal(0),
        long_short_ratio=Decimal(1),
        long_account_percent=Decimal("0.5"),
        short_account_percent=Decimal("0.5"),
    )
    long_conf = AlgorithmConfluenceSchema(
        ema_alignment=False,
        rsi_favorable=False,
        volume_above_average=False,
        price_at_bollinger=False,
        funding_favorable=False,
        oi_supports_direction=False,
        oi_funding_divergence=False,
        volume_spike=False,
        score=0,
    )
    short_conf = AlgorithmConfluenceSchema(
        ema_alignment=False,
        rsi_favorable=False,
        volume_above_average=False,
        price_at_bollinger=False,
        funding_favorable=False,
        oi_supports_direction=False,
        oi_funding_divergence=False,
        volume_spike=False,
        score=0,
    )
    confluence = DualConfluenceSchema(
        long=long_conf,
        short=short_conf,
        detected_side="LONG",
    )
    account_state = AccountStateSchema(
        total_balance_usdt=Decimal(1000),
        available_balance_usdt=Decimal(1000),
        locked_balance_usdt=Decimal(0),
        unrealized_pnl=Decimal(0),
        peak_balance=Decimal(1000),
        current_drawdown_percent=Decimal(0),
        updated_at=now,
    )
    return TradingDependenciesSchema(
        symbol="BTCUSDT",
        current_price=Decimal(105),
        timeframe="15m",
        recent_candles=[candle],
        indicators=indicators,
        order_flow=order_flow,
        algorithm_confluence=confluence,
        volatility_regime=VolatilityRegime.NORMAL,
        account_state=account_state,
        open_positions=[],
    )


@pytest.mark.asyncio
async def test_reasoning_loop_enqueues_decision() -> None:
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(
        return_value=PipelineResult(
            gates=_full_gates(6),
            scout=ScoutDecisionSchema(
                verdict="INTERESTING",
                reason="ok",
                pattern_detected=None,
            ),
            analyst=AnalystDecisionSchema(
                setup_valid=True,
                direction="LONG",
                confluence_score=7,
                key_levels=KeyLevelsSchema(levels=[]),
                reasoning=_ANALYST_REASONING,
            ),
            trader=_long_trader_decision(),
            geometry=_LONG_GEOMETRY,
            trader_deps=deps,
        ),
    )
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
    )

    task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
    for _ in range(20):
        await asyncio.sleep(0)
        if redis_client.client.lpush.call_count > 0:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    _assert_long_btc_enqueued(redis_client)


@pytest.mark.asyncio
async def test_decision_message_includes_leverage() -> None:
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(
        return_value=PipelineResult(
            gates=_full_gates(6),
            scout=ScoutDecisionSchema(
                verdict="INTERESTING",
                reason="ok",
                pattern_detected=None,
            ),
            analyst=AnalystDecisionSchema(
                setup_valid=True,
                direction="LONG",
                confluence_score=7,
                key_levels=KeyLevelsSchema(levels=[]),
                reasoning=_ANALYST_REASONING,
            ),
            trader=_long_trader_decision(),
            geometry=_LONG_GEOMETRY,
            trader_deps=deps,
        ),
    )
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
    )

    task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
    for _ in range(20):
        await asyncio.sleep(0)
        if redis_client.client.lpush.call_count > 0:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    import json

    pushed_data = redis_client.client.lpush.call_args[0][1]
    message = json.loads(pushed_data)
    assert message["leverage"] == 5


@pytest.mark.asyncio
async def test_backoff_on_all_skip() -> None:
    """When all symbols SKIP for 3+ cycles, the sleep interval ramps up."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(
        return_value=PipelineResult(
            scout=ScoutDecisionSchema(
                verdict="SKIP",
                reason="dead market",
                pattern_detected=None,
            ),
        ),
    )
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=10,
    )

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(200):
            await original_sleep(0)
            if len(sleep_durations) >= 3:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert len(sleep_durations) >= 3
    # Progressive staircase: cycles 1-2 stay at base (one and two idle
    # cycles are below the first stair), cycle 3 crosses the 3-idle stair
    # and jumps to 240s.
    assert sleep_durations[0] == 10.0
    assert sleep_durations[1] == 10.0
    assert sleep_durations[2] == 240.0


@pytest.mark.asyncio
async def test_backoff_resets_on_interesting() -> None:
    """After ramping up, an INTERESTING verdict must reset to the base interval."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)

    call_count = 0

    async def _alternating_run(symbol: str, deps_provider: object) -> PipelineResult:
        nonlocal call_count
        call_count += 1
        # First 3 cycles SKIP so we reach the first staircase stair (240s),
        # then cycle 4 fires INTERESTING so we can observe the reset.
        if call_count <= 3:
            return PipelineResult(
                scout=ScoutDecisionSchema(
                    verdict="SKIP", reason="dead", pattern_detected=None
                ),
            )
        return PipelineResult(
            scout=ScoutDecisionSchema(
                verdict="INTERESTING", reason="volume", pattern_detected=None
            ),
        )

    router = AsyncMock()
    router.run = AsyncMock(side_effect=_alternating_run)
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=10,
    )

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(200):
            await original_sleep(0)
            if len(sleep_durations) >= 4:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert len(sleep_durations) >= 4
    # Cycles 1-2 stay at base, cycle 3 jumps to 240s (first stair), cycle 4
    # sees INTERESTING and resets back to base 10s.
    assert sleep_durations[0] == 10.0
    assert sleep_durations[1] == 10.0
    assert sleep_durations[2] == 240.0
    assert sleep_durations[3] == 10.0


def _make_skip_result() -> PipelineResult:
    return PipelineResult(
        scout=ScoutDecisionSchema(verdict="SKIP", reason="dead", pattern_detected=None),
    )


def _make_analyst_result() -> PipelineResult:
    return PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="volume", pattern_detected=None
        ),
        analyst=AnalystDecisionSchema(
            setup_valid=False,
            direction="LONG",
            confluence_score=5,
            key_levels=KeyLevelsSchema(levels=[]),
            reasoning=_ANALYST_REASONING,
        ),
    )


@pytest.mark.asyncio
async def test_cooldown_after_analyst_skips_cycles() -> None:
    """After Analyst rejection, symbol should be skipped only when BOTH directions
    are on cooldown. _make_analyst_result returns direction=LONG, so only LONG
    gets a cooldown. Since SHORT has no cooldown, the symbol is re-evaluated
    every cycle (direction-aware cooldowns).
    """
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_analyst_result())
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
        analyst_cooldown_cycles=2,
    )

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(200):
            await original_sleep(0)
            if len(sleep_durations) >= 3:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # With direction-aware cooldowns, a single-direction rejection (LONG)
    # does NOT block the symbol from re-evaluation (SHORT may be viable).
    # Router is called every cycle.
    assert router.run.call_count >= 3


@pytest.mark.asyncio
async def test_skip_symbol_with_open_position() -> None:
    """Symbols with open positions should be skipped entirely."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_skip_result())
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    now = datetime.now(UTC)
    mock_state_manager = MagicMock()
    mock_state_manager.get_account_state = AsyncMock(return_value=None)
    mock_state_manager.get_all_positions = AsyncMock(
        return_value=[
            PositionSchema(
                id="pos-1",
                symbol="BTCUSDT",
                side="LONG",
                quantity=Decimal("0.1"),
                entry_price=Decimal(50000),
                stop_loss=Decimal(49000),
                take_profit=Decimal(52000),
                current_stop_loss=Decimal(49000),
                management_config=PositionManagementConfigSchema(),
                opened_at=now,
                updated_at=now,
            ),
        ],
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
    )

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(
            _strategy_loop(loop, redis_client, mock_state_manager).run()
        )
        for _ in range(50):
            await original_sleep(0)
            if len(sleep_durations) >= 2:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    # Router should never be called because position is open
    router.run.assert_not_called()


@pytest.mark.asyncio
async def test_volatility_gate_reports_as_scout_scan() -> None:
    """Volatility-gated SKIP now appears as a scout_scan action."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(
        return_value=PipelineResult(
            scout=ScoutDecisionSchema(
                verdict="SKIP",
                reason="Volatility regime LOW blocks trading",
                pattern_detected=None,
            ),
        ),
    )
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    ui_publisher = CollectingUiPublisher()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
        ui_recorder=_recorder(ui_publisher),
    )

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(50):
            await original_sleep(0)
            if len(sleep_durations) >= 1:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    scout_events = [d for d in ui_publisher.decisions() if d.stage == "scout"]
    assert len(scout_events) >= 1
    assert scout_events[0].verdict == "SKIP"
    assert scout_events[0].latency_ms is not None
    assert "Volatility regime LOW" in scout_events[0].summary


def _make_analyst_result_with_confluence(confluence_score: int) -> PipelineResult:
    return PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="volume", pattern_detected=None
        ),
        analyst=AnalystDecisionSchema(
            setup_valid=False,
            direction="LONG",
            confluence_score=confluence_score,
            key_levels=KeyLevelsSchema(levels=[]),
            reasoning=_ANALYST_REASONING,
        ),
    )


def test_graduated_cooldown_low_confluence() -> None:
    """Confluence <= 2 should produce 3x the base cooldown."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    assert loop._cooldowns.compute_rejection_cooldown(1, _full_gates(6)) == 9
    assert loop._cooldowns.compute_rejection_cooldown(2, _full_gates(6)) == 9


def test_cooldown_bands_shift_down_with_missing_signals() -> None:
    """With 6/9 signals the reject band tops at 3 and the low band at 1."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    scaled = _gates(effective_regime_gate(VolatilityRegime.NORMAL, 6), 6)

    assert loop._cooldowns.compute_rejection_cooldown(1, scaled) == 9
    assert loop._cooldowns.compute_rejection_cooldown(2, scaled) == 6

    rejected = _make_analyst_decision(
        setup_valid=False, direction="LONG", confluence_score=3
    )
    loop._cooldowns.apply_analyst_cooldown("BTCUSDT", rejected, scaled)
    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 1

    borderline = _make_analyst_decision(
        setup_valid=False, direction="SHORT", confluence_score=4
    )
    loop._cooldowns.apply_analyst_cooldown("BTCUSDT", borderline, scaled)
    assert loop._state.consecutive_rejections("BTCUSDT", "SHORT") == 0
    loop._cooldowns.apply_analyst_cooldown("BTCUSDT", borderline, _full_gates(6))
    assert loop._state.consecutive_rejections("BTCUSDT", "SHORT") == 1


def test_graduated_cooldown_reject_band_high_side() -> None:
    """Confluence 3 (top of reject band) should produce 2x the base cooldown."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    assert loop._cooldowns.compute_rejection_cooldown(3, _full_gates(6)) == 6


def _make_analyst_decision(
    *,
    setup_valid: bool,
    direction: Literal["LONG", "SHORT", "NEUTRAL"],
    confluence_score: int,
) -> AnalystDecisionSchema:
    return AnalystDecisionSchema(
        setup_valid=setup_valid,
        direction=direction,
        confluence_score=confluence_score,
        key_levels=KeyLevelsSchema(levels=[]),
        reasoning=_ANALYST_REASONING,
    )


def test_analyst_cooldown_reject_band_escalates() -> None:
    """Score <= 3 + invalid increments rejection counter and uses base*multiplier."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    analyst = _make_analyst_decision(
        setup_valid=False,
        direction="LONG",
        confluence_score=2,
    )

    loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT",
        analyst,
        _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
    )
    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 1
    assert loop._state.cooldown("BTCUSDT", "LONG") == 9  # base=9 * mult=1

    loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT",
        analyst,
        _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
    )
    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 2
    assert loop._state.cooldown("BTCUSDT", "LONG") == 18  # base=9 * mult=2


def test_analyst_cooldown_borderline_band_no_escalation() -> None:
    """Borderline band + invalid gets a light cooldown and does NOT escalate counts."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )

    borderline_scores = tuple(range(CONFLUENCE_REJECT_MAX + 1, CONFLUENCE_ENTER_MIN))
    for score in borderline_scores:
        analyst = _make_analyst_decision(
            setup_valid=False,
            direction="LONG",
            confluence_score=score,
        )
        loop._cooldowns.apply_analyst_cooldown(
            "BTCUSDT",
            analyst,
            _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
        )
        assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 0
        assert (
            loop._state.cooldown("BTCUSDT", "LONG") == 1
        )  # _BORDERLINE_COOLDOWN_CYCLES


def test_analyst_cooldown_llm_rejects_high_confluence() -> None:
    """Score >= 6 but setup_valid=False also lands in the light-cooldown branch."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    analyst = _make_analyst_decision(
        setup_valid=False,
        direction="LONG",
        confluence_score=9,
    )
    loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT",
        analyst,
        _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
    )

    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 0
    assert loop._state.cooldown("BTCUSDT", "LONG") == 1


def test_analyst_cooldown_valid_setup_clears_rejection_counter() -> None:
    """A valid setup at/above the entry gate resets rejection counters."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    loop._state.set_cooldown("BTCUSDT", "LONG", 0)
    # Seed three prior rejections via the tracker API.
    for _ in range(3):
        loop._state.bump_rejection("BTCUSDT", "LONG")

    analyst = _make_analyst_decision(
        setup_valid=True,
        direction="LONG",
        confluence_score=7,
    )
    loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT",
        analyst,
        _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
    )

    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 0


def test_should_enqueue_requires_confluence_entry_gate() -> None:
    """_should_enqueue must block scores below the entry gate even if valid."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    deps = _build_deps()

    borderline = PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING",
            reason="ok",
            pattern_detected=None,
        ),
        analyst=_make_analyst_decision(
            setup_valid=True,
            direction="LONG",
            confluence_score=4,
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=deps,
    )
    assert loop._should_enqueue(borderline) is False

    at_gate = PipelineResult(
        gates=_full_gates(6),
        scout=borderline.scout,
        analyst=_make_analyst_decision(
            setup_valid=True,
            direction="LONG",
            confluence_score=6,
        ),
        trader=borderline.trader,
        trader_deps=deps,
    )
    assert loop._should_enqueue(at_gate) is True


@pytest.mark.parametrize(
    ("regime", "score", "expected_enqueue"),
    [
        # NORMAL regime has gate 6.
        (VolatilityRegime.NORMAL, 5, False),
        (VolatilityRegime.NORMAL, 6, True),
        # HIGH regime has gate 7.
        (VolatilityRegime.HIGH, 6, False),
        (VolatilityRegime.HIGH, 7, True),
        # EXTREME regime has gate 8.
        (VolatilityRegime.EXTREME, 7, False),
        (VolatilityRegime.EXTREME, 8, True),
        # LOW regime has gate 7.
        (VolatilityRegime.LOW, 6, False),
        (VolatilityRegime.LOW, 7, True),
    ],
)
def test_should_enqueue_gated_by_regime_specific_min(
    regime: VolatilityRegime,
    score: int,
    expected_enqueue: bool,
) -> None:
    """The escalation gate must track the regime-specific minimum score."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    deps = _build_deps().model_copy(update={"volatility_regime": regime})

    result = PipelineResult(
        gates=_full_gates(confluence_enter_min_for_regime(regime)),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING",
            reason="ok",
            pattern_detected=None,
        ),
        analyst=_make_analyst_decision(
            setup_valid=True,
            direction="LONG",
            confluence_score=score,
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=deps,
    )
    assert loop._should_enqueue(result) is expected_enqueue


@pytest.mark.parametrize(
    "regime",
    [
        VolatilityRegime.NORMAL,
        VolatilityRegime.HIGH,
        VolatilityRegime.EXTREME,
        VolatilityRegime.LOW,
    ],
)
def test_analyst_cooldown_borderline_uses_regime_gate(
    regime: VolatilityRegime,
) -> None:
    """HIGH/EXTREME regimes widen the borderline band: a score of 6 under
    HIGH (gate=7) lands in the borderline band, not the "valid" branch.
    """
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )
    # setup_valid=False with a score equal to NORMAL gate (6). Only NORMAL
    # would place this in the "valid cleanup" path; HIGH/EXTREME/LOW push
    # it into the borderline band (1-cycle cooldown, no escalation).
    analyst = _make_analyst_decision(
        setup_valid=False,
        direction="LONG",
        confluence_score=6,
    )

    loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT", analyst, _full_gates(confluence_enter_min_for_regime(regime))
    )
    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 0
    # Every regime funnels an invalid setup at score=6 into the borderline
    # cooldown because the NORMAL branch only fires when setup_valid=True.
    assert loop._state.cooldown("BTCUSDT", "LONG") == 1


@pytest.fixture
def scaled_loop() -> LlmPipelinePlugin:
    return LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )


def _scaled_gate_result(gates: ConfluenceGatesSchema) -> PipelineResult:
    """NORMAL-regime valid LONG at raw score 5; the gate is carried, not derived."""
    return PipelineResult(
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="ok", pattern_detected=None
        ),
        analyst=_make_analyst_decision(
            setup_valid=True, direction="LONG", confluence_score=5
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=_build_deps(),
        gates=gates,
    )


def test_should_enqueue_uses_carried_scaled_gate(
    scaled_loop: LlmPipelinePlugin,
) -> None:
    scaled = _gates(effective_regime_gate(VolatilityRegime.NORMAL, 6), 6)
    full = _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL))

    assert scaled_loop._should_enqueue(_scaled_gate_result(scaled)) is True
    assert scaled_loop._should_enqueue(_scaled_gate_result(full)) is False


def test_pipeline_result_requires_gate_with_analyst_decision() -> None:
    with pytest.raises(ValueError, match="gates are required"):
        PipelineResult(
            scout=ScoutDecisionSchema(
                verdict="INTERESTING", reason="ok", pattern_detected=None
            ),
            analyst=_make_analyst_decision(
                setup_valid=True, direction="LONG", confluence_score=6
            ),
        )


def test_cooldown_treats_carried_scaled_gate_as_valid_entry(
    scaled_loop: LlmPipelinePlugin,
) -> None:
    scaled = _gates(effective_regime_gate(VolatilityRegime.NORMAL, 6), 6)
    analyst = _make_analyst_decision(
        setup_valid=True, direction="LONG", confluence_score=5
    )

    scaled_loop._cooldowns.apply_analyst_cooldown("BTCUSDT", analyst, scaled)
    assert scaled_loop._state.cooldown("BTCUSDT", "LONG") == 0

    scaled_loop._cooldowns.apply_analyst_cooldown(
        "BTCUSDT",
        analyst,
        _full_gates(confluence_enter_min_for_regime(VolatilityRegime.NORMAL)),
    )
    assert scaled_loop._state.cooldown("BTCUSDT", "LONG") == 1


def _make_trade_result() -> PipelineResult:
    deps = _build_deps()
    return PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="ok", pattern_detected=None
        ),
        analyst=AnalystDecisionSchema(
            setup_valid=True,
            direction="LONG",
            confluence_score=7,
            key_levels=KeyLevelsSchema(levels=[]),
            reasoning=_ANALYST_REASONING,
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=deps,
    )


@pytest.mark.asyncio
async def test_filter_chain_blocks_trade() -> None:
    """When filter chain rejects, decision is NOT enqueued and rejection is reported."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_trade_result())
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()
    ui_publisher = CollectingUiPublisher()

    mock_filter_chain = AsyncMock()
    mock_filter_chain.evaluate = AsyncMock(
        return_value=FilterChainResultSchema(
            is_allowed=False,
            rejection_reason="crowded_long",
            results=[
                FilterResultSchema(name="funding", is_allowed=False, reason="crowded"),
            ],
            volatility_regime=VolatilityRegime.NORMAL,
            volatility_zscore=Decimal("0.5"),
        ),
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
        ui_recorder=_recorder(ui_publisher),
        filter_chain=mock_filter_chain,
    )

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(50):
            await original_sleep(0)
            if len(sleep_durations) >= 1:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    redis_client.client.lpush.assert_not_called()
    rejections = [d for d in ui_publisher.decisions() if d.stage == "filter"]
    assert len(rejections) >= 1
    assert rejections[0].verdict == "BLOCKED"
    assert "crowded_long" in rejections[0].summary


@pytest.mark.asyncio
async def test_filter_chain_allows_trade() -> None:
    """When filter chain allows, decision IS enqueued."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_trade_result())
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    mock_filter_chain = AsyncMock()
    mock_filter_chain.evaluate = AsyncMock(
        return_value=FilterChainResultSchema(
            is_allowed=True,
            results=[],
            volatility_regime=VolatilityRegime.NORMAL,
            volatility_zscore=Decimal("0.5"),
        ),
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
        filter_chain=mock_filter_chain,
    )

    task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
    for _ in range(20):
        await asyncio.sleep(0)
        if redis_client.client.lpush.call_count > 0:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    _assert_long_btc_enqueued(redis_client)


@pytest.mark.asyncio
async def test_no_filter_chain_passes_through() -> None:
    """Without filter_chain (None), decisions are enqueued as before."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_trade_result())
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
    )

    task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
    for _ in range(20):
        await asyncio.sleep(0)
        if redis_client.client.lpush.call_count > 0:
            break
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    _assert_long_btc_enqueued(redis_client)


def test_consecutive_rejections_escalate_cooldown() -> None:
    """Repeated analyst rejections for the same symbol+direction increase cooldown."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
        max_consecutive_rejection_multiplier=5,
    )

    # First rejection: confluence=2 → base=9, multiplier=min(1,5)=1
    count = loop._state.bump_rejection("BTCUSDT", "LONG")
    base = loop._cooldowns.compute_rejection_cooldown(2, _full_gates(6))
    multiplier = min(count, loop._cooldowns.max_rejection_multiplier)
    assert base == 9
    assert base * multiplier == 9  # 9 * 1

    # Second rejection: multiplier=min(2,5)=2
    count = loop._state.bump_rejection("BTCUSDT", "LONG")
    multiplier = min(count, loop._cooldowns.max_rejection_multiplier)
    assert base * multiplier == 18  # 9 * 2

    # Sixth rejection: capped at 5
    # Jump straight to 5 via the tracker, then bump once more.
    for _ in range(5 - loop._state.consecutive_rejections("BTCUSDT", "LONG")):
        loop._state.bump_rejection("BTCUSDT", "LONG")
    count = loop._state.bump_rejection("BTCUSDT", "LONG")
    multiplier = min(count, loop._cooldowns.max_rejection_multiplier)
    assert base * multiplier == 45  # 9 * 5 (capped)


def test_consecutive_rejections_reset_on_valid_analyst() -> None:
    """A valid analyst result resets the rejection counter for that direction."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )

    # Accumulate 3 rejections
    for _ in range(3):
        loop._state.bump_rejection("BTCUSDT", "LONG")

    # Reset (mirrors _handle_symbol logic on valid analyst)
    loop._state.clear_rejections("BTCUSDT", "LONG")
    assert loop._state.consecutive_rejections("BTCUSDT", "LONG") == 0

    # Next rejection starts fresh from multiplier=1
    count = loop._state.bump_rejection("BTCUSDT", "LONG")
    base = loop._cooldowns.compute_rejection_cooldown(2, _full_gates(6))
    multiplier = min(count, loop._cooldowns.max_rejection_multiplier)
    assert multiplier == 1
    assert base * multiplier == 9


def test_direction_aware_cooldown_allows_opposite_direction() -> None:
    """SHORT cooldown should not block LONG evaluation on the same symbol."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TAOUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )

    # Set SHORT cooldown only
    loop._state.set_cooldown("TAOUSDT", "SHORT", 10)
    loop._state.set_cooldown("TAOUSDT", "LONG", 0)

    # tick_cooldowns should return False (not all blocked)
    assert loop._cooldowns.tick("TAOUSDT") is False


def test_direction_aware_cooldown_blocks_when_both_blocked() -> None:
    """When both LONG and SHORT are on cooldown, the symbol should be skipped."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TAOUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )

    # Set both cooldowns
    loop._state.set_cooldown("TAOUSDT", "LONG", 5)
    loop._state.set_cooldown("TAOUSDT", "SHORT", 10)

    # Should block
    assert loop._cooldowns.tick("TAOUSDT") is True
    # Cooldowns should have decremented
    assert loop._state.cooldown("TAOUSDT", "LONG") == 4
    assert loop._state.cooldown("TAOUSDT", "SHORT") == 9


def test_neutral_rejection_blocks_both_directions() -> None:
    """A NEUTRAL rejection should set cooldown for both LONG and SHORT."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        analyst_cooldown_cycles=3,
    )

    # Simulate NEUTRAL rejection (mirrors _handle_symbol logic)
    direction = "NEUTRAL"
    cooldown_dirs = ["LONG", "SHORT"] if direction == "NEUTRAL" else [direction]
    for d in cooldown_dirs:
        count = loop._state.bump_rejection("BTCUSDT", d)
        base = loop._cooldowns.compute_rejection_cooldown(
            3, _full_gates(6)
        )  # top of reject band
        multiplier = min(count, loop._cooldowns.max_rejection_multiplier)
        loop._state.set_cooldown("BTCUSDT", d, base * multiplier)

    assert loop._state.cooldown("BTCUSDT", "LONG") == 6  # base=6 * mult=1
    assert loop._state.cooldown("BTCUSDT", "SHORT") == 6


def _make_wait_result(
    direction: Literal["LONG", "SHORT", "NEUTRAL"] = "LONG",
) -> PipelineResult:
    return PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="volume", pattern_detected=None
        ),
        analyst=AnalystDecisionSchema(
            setup_valid=True,
            direction=direction,
            confluence_score=7,
            key_levels=KeyLevelsSchema(levels=[]),
            reasoning=_ANALYST_REASONING,
        ),
        trader=TradeDecisionSchema(
            action="WAIT",
            confidence=0.5,
            reasoning=_TRADER_REASONING,
        ),
    )


def test_consecutive_waits_apply_cooldown() -> None:
    """After 5 consecutive WAITs, cooldown is set for (symbol, direction)."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TONUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    result = _make_wait_result("LONG")

    # Simulate 5 consecutive WAITs (threshold=5)
    for _ in range(5):
        loop._cooldowns.track_consecutive_waits("TONUSDT", result)

    assert loop._state.consecutive_waits("TONUSDT", "LONG") == 5
    assert loop._state.cooldown("TONUSDT", "LONG") > 0


def test_consecutive_waits_reset_on_trade() -> None:
    """Trade enqueue clears WAIT counters for the symbol."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TONUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )

    # Accumulate some WAITs
    for _ in range(5):
        loop._state.bump_wait("TONUSDT", "LONG")
    for _ in range(2):
        loop._state.bump_wait("TONUSDT", "SHORT")

    # Simulate trade enqueue reset (mirrors _handle_symbol logic)
    loop._state.clear_waits("TONUSDT", "LONG")
    loop._state.clear_waits("TONUSDT", "SHORT")

    assert loop._state.consecutive_waits("TONUSDT", "LONG") == 0
    assert loop._state.consecutive_waits("TONUSDT", "SHORT") == 0


def test_consecutive_waits_escalate() -> None:
    """6th+ WAITs increase cooldown, capped at max."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TONUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    result = _make_wait_result("LONG")

    # 7 consecutive WAITs (threshold=5, base=2)
    for _ in range(7):
        loop._cooldowns.track_consecutive_waits("TONUSDT", result)

    assert loop._state.consecutive_waits("TONUSDT", "LONG") == 7
    # count=7, excess=7-5+1=3, cooldown=min(2*3, 12)=6
    assert loop._state.cooldown("TONUSDT", "LONG") == 6

    # Push to cap (15+ waits)
    for _ in range(8):
        loop._cooldowns.track_consecutive_waits("TONUSDT", result)

    assert loop._state.consecutive_waits("TONUSDT", "LONG") == 15
    # excess=15-5+1=11, cooldown=min(2*11, 12)=12
    assert loop._state.cooldown("TONUSDT", "LONG") == 12


def test_consecutive_waits_no_cooldown_below_threshold() -> None:
    """Fewer than 5 WAITs should not set any cooldown."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["TONUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    result = _make_wait_result("LONG")

    loop._cooldowns.track_consecutive_waits("TONUSDT", result)
    loop._cooldowns.track_consecutive_waits("TONUSDT", result)

    assert loop._state.consecutive_waits("TONUSDT", "LONG") == 2
    assert loop._state.cooldown("TONUSDT", "LONG") == 0


@pytest.mark.asyncio
async def test_pipeline_complete_event_recorded() -> None:
    """When all 3 tiers fire, a pipeline_complete event is recorded."""
    deps = _build_deps()
    provider = DummyDepsProvider(deps)
    router = AsyncMock()
    router.run = AsyncMock(return_value=_make_wait_result("LONG"))
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock()
    ui_publisher = CollectingUiPublisher()

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=router,
        deps_provider=provider,
        interval_s=1,
        ui_recorder=_recorder(ui_publisher),
    )

    sleep_durations: list[float] = []
    original_sleep = asyncio.sleep

    async def _capture_sleep(duration: float) -> None:
        sleep_durations.append(duration)
        await original_sleep(0)

    with unittest.mock.patch("asyncio.sleep", side_effect=_capture_sleep):
        task = asyncio.create_task(_strategy_loop(loop, redis_client).run())
        for _ in range(50):
            await original_sleep(0)
            if len(sleep_durations) >= 1:
                break
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    first_run = ui_publisher.decisions()[:3]
    assert [(d.stage, d.verdict) for d in first_run] == [
        ("scout", "INTERESTING"),
        ("analyst", "LONG"),
        ("trader", "WAIT"),
    ]


# ===========================================================================
# C6 — Geometry reject suppression (report_2026_06_11b)
# ===========================================================================


def _make_geometry_reject_result() -> PipelineResult:
    """Pipeline result where the Trader geometry check failed."""
    return PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="vol", pattern_detected=None
        ),
        analyst=_make_analyst_decision(
            setup_valid=True, direction="LONG", confluence_score=7
        ),
        trader=TradeDecisionSchema(
            action="WAIT",
            confidence=0.5,
            reasoning=(
                "Geometry reject — R:R unachievable with current ATR and price levels."
            ),
        ),
        trader_stop_reason="geometry_reject",
    )


def test_geometry_reject_counter_increments_on_each_reject() -> None:
    """_track_geometry_rejects increments the symbol counter on geometry_reject."""
    from kavzi_trader.orchestrator.loops.reasoning_config import (
        ReasoningLoopConfigSchema,
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        reasoning_config=ReasoningLoopConfigSchema(
            geometry_reject_cooldown_threshold=3,
            geometry_reject_cooldown_cycles=4,
        ),
    )
    result = _make_geometry_reject_result()

    loop._cooldowns.track_geometry_rejects("BTCUSDT", result)
    assert loop._state.geometry_rejects("BTCUSDT") == 1

    loop._cooldowns.track_geometry_rejects("BTCUSDT", result)
    assert loop._state.geometry_rejects("BTCUSDT") == 2


def test_geometry_reject_cooldown_applied_at_threshold() -> None:
    """After threshold geometry rejects, both directions get a cooldown and the
    counter resets to zero."""
    from kavzi_trader.orchestrator.loops.reasoning_config import (
        ReasoningLoopConfigSchema,
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        reasoning_config=ReasoningLoopConfigSchema(
            geometry_reject_cooldown_threshold=3,
            geometry_reject_cooldown_cycles=4,
        ),
    )
    result = _make_geometry_reject_result()

    for _ in range(3):
        loop._cooldowns.track_geometry_rejects("BTCUSDT", result)

    assert loop._state.cooldown("BTCUSDT", "LONG") == 4
    assert loop._state.cooldown("BTCUSDT", "SHORT") == 4
    assert loop._state.geometry_rejects("BTCUSDT") == 0


def test_geometry_reject_counter_clears_on_successful_trader() -> None:
    """When trader_stop_reason='ok', the geometry reject counter resets."""
    from kavzi_trader.orchestrator.loops.reasoning_config import (
        ReasoningLoopConfigSchema,
    )

    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        reasoning_config=ReasoningLoopConfigSchema(
            geometry_reject_cooldown_threshold=3,
            geometry_reject_cooldown_cycles=4,
        ),
    )

    reject_result = _make_geometry_reject_result()
    loop._cooldowns.track_geometry_rejects("BTCUSDT", reject_result)
    loop._cooldowns.track_geometry_rejects("BTCUSDT", reject_result)
    assert loop._state.geometry_rejects("BTCUSDT") == 2

    success_result = PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING", reason="vol", pattern_detected=None
        ),
        analyst=_make_analyst_decision(
            setup_valid=True, direction="LONG", confluence_score=7
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=_build_deps(),
        trader_stop_reason="ok",
    )
    loop._cooldowns.track_geometry_rejects("BTCUSDT", success_result)

    assert loop._state.geometry_rejects("BTCUSDT") == 0


def test_confluence_thresholds_after_wu6_shift() -> None:
    assert CONFLUENCE_ENTER_MIN == 6
    assert CONFLUENCE_REJECT_MAX == 4


def test_should_enqueue_blocks_confluence_score_five_after_wu6() -> None:
    """WU-6: score=5 used to pass the old ENTER=5 gate; after the shift
    it lives inside the hysteresis band and must NOT enqueue."""
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
    )
    deps = _build_deps()
    result = PipelineResult(
        gates=_full_gates(6),
        scout=ScoutDecisionSchema(
            verdict="INTERESTING",
            reason="ok",
            pattern_detected=None,
        ),
        analyst=_make_analyst_decision(
            setup_valid=True,
            direction="LONG",
            confluence_score=5,
        ),
        trader=_long_trader_decision(),
        geometry=_LONG_GEOMETRY,
        trader_deps=deps,
    )
    assert loop._should_enqueue(result) is False


def _make_loop(
    redis_client: AsyncMock,
    filter_chain: AsyncMock | None = None,
    position_management: PositionManagementConfigSchema | None = None,
) -> LlmPipelinePlugin:
    return LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=position_management or PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(run=AsyncMock(return_value=_make_trade_result())),
        deps_provider=DummyDepsProvider(_build_deps()),
        interval_s=1,
        filter_chain=filter_chain,
    )


def _allowing_chain(size_multiplier: Decimal) -> AsyncMock:
    chain = AsyncMock()
    chain.evaluate = AsyncMock(
        return_value=FilterChainResultSchema(
            is_allowed=True,
            size_multiplier=size_multiplier,
            volatility_regime=VolatilityRegime.NORMAL,
            volatility_zscore=Decimal("0.5"),
        ),
    )
    return chain


def _enqueued_decision(redis_client: AsyncMock) -> DecisionMessageSchema:
    payload = redis_client.client.lpush.call_args.args[1]
    return DecisionMessageSchema.model_validate_json(payload)


async def _run_one_tick(plugin: LlmPipelinePlugin, redis_client: AsyncMock) -> None:
    """Drive the strategy loop through exactly one tick, stopping at its sleep."""

    async def _stop(_duration: float) -> None:
        raise asyncio.CancelledError

    with (
        unittest.mock.patch("asyncio.sleep", side_effect=_stop),
        pytest.raises(asyncio.CancelledError),
    ):
        await _strategy_loop(plugin, redis_client).run()


@pytest.mark.asyncio
async def test_filter_size_multiplier_is_carried_into_decision() -> None:
    redis_client = AsyncMock()
    loop = _make_loop(redis_client, _allowing_chain(Decimal("0.4")))

    await _run_one_tick(loop, redis_client)

    assert _enqueued_decision(redis_client).size_multiplier == Decimal("0.4")


@pytest.mark.asyncio
async def test_decision_without_filter_chain_keeps_full_size() -> None:
    redis_client = AsyncMock()
    loop = _make_loop(redis_client)

    await _run_one_tick(loop, redis_client)

    assert _enqueued_decision(redis_client).size_multiplier == Decimal(1)


@pytest.mark.asyncio
async def test_configured_position_management_reaches_decision() -> None:
    redis_client = AsyncMock()
    tuned = PositionManagementConfigSchema(
        partial_exit_at_fraction=Decimal("0.80"),
        partial_exit_size=Decimal("0.25"),
        partial_exit_min_profit_atr=Decimal("1.5"),
        stall_min_progress_atr=Decimal("0.5"),
    )
    loop = _make_loop(redis_client, position_management=tuned)

    await _run_one_tick(loop, redis_client)

    assert _enqueued_decision(redis_client).position_management == tuned


@pytest.mark.asyncio
async def test_cooldown_set_only_after_successful_enqueue() -> None:
    redis_client = AsyncMock()
    loop = _make_loop(redis_client)

    await _run_one_tick(loop, redis_client)

    # post-trade cooldown is analyst_cooldown_cycles (3) x 3
    assert loop._state.cooldown("BTCUSDT", "LONG") == 9
    assert loop._state.cooldown("BTCUSDT", "SHORT") == 9


@pytest.mark.asyncio
async def test_failed_enqueue_does_not_burn_cooldown() -> None:
    redis_client = AsyncMock()
    redis_client.client.lpush = AsyncMock(side_effect=RuntimeError("redis down"))
    loop = _make_loop(redis_client)

    await _run_one_tick(loop, redis_client)

    assert loop._state.cooldown("BTCUSDT", "LONG") == 0
    assert loop._state.cooldown("BTCUSDT", "SHORT") == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(("available", "shift"), [(9, 0), (6, 1)])
async def test_filter_chain_gets_threshold_shift_from_gates(
    available: int, shift: int
) -> None:
    mock_filter_chain = AsyncMock()
    loop = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT"],
        router=AsyncMock(),
        deps_provider=AsyncMock(),
        filter_chain=mock_filter_chain,
    )
    result = _make_trade_result()
    result.gates = _gates(
        effective_regime_gate(VolatilityRegime.NORMAL, available), available
    )

    await loop._run_filter_chain(result, [])

    params = mock_filter_chain.evaluate.call_args.args[0]
    assert params.confluence_threshold_shift == shift


@pytest.mark.asyncio
async def test_tick_refreshes_the_daily_trend_of_every_coin() -> None:
    tracker = AsyncMock()
    plugin = LlmPipelinePlugin(
        clock=_FROZEN_CLOCK,
        position_management=PositionManagementConfigSchema(),
        symbols=["BTCUSDT", "ETHUSDT"],
        router=AsyncMock(run=AsyncMock(return_value=_make_trade_result())),
        deps_provider=DummyDepsProvider(_build_deps()),
        trend_tracker=tracker,
    )

    await _run_one_tick(plugin, AsyncMock())

    assert [c.args[0] for c in tracker.current.await_args_list] == [
        "BTCUSDT",
        "ETHUSDT",
    ]
