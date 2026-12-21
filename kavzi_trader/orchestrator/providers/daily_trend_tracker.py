import logging
from decimal import Decimal
from typing import Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict

from kavzi_trader.domain.daily_trend import DailyTrendSchema, DailyTrendState
from kavzi_trader.strategies.trend.daily_close_provider import DailyCloseProvider
from kavzi_trader.strategies.trend.intraday_close_provider import (
    IntradayCloseProvider,
)
from kavzi_trader.strategies.trend.two_sided_channel_state_machine import (
    LONG,
    SHORT,
    TwoSidedChannelStateMachine,
)

logger = logging.getLogger(__name__)

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
HOURS_PER_DAY = 24
# Long enough for a state that began months ago to still be carried today.
HISTORY_DAYS = 120


class BrainTrendReporter(Protocol):
    async def record_brain_trend(
        self, symbol: str, trend: DailyTrendSchema, next_check_ms: int
    ) -> None: ...


class _CachedTrendSchema(BaseModel):
    slot_ms: int
    trend: DailyTrendSchema

    model_config = ConfigDict(frozen=True)


class DailyTrendTracker:
    """Two-sided daily Donchian state per symbol, recomputed once per check slot.

    Feeds the Brain the same channel the paper trend rule trades, with a short
    side added: a close below the channel low goes SHORT, covered at the midpoint.
    """

    def __init__(
        self,
        daily: DailyCloseProvider,
        intraday: IntradayCloseProvider | None,
        lookback: int,
        check_hours: int,
        reporter: BrainTrendReporter | None = None,
    ) -> None:
        if lookback < 1:
            msg = f"lookback must be positive, got {lookback}"
            raise ValueError(msg)
        if not 1 <= check_hours <= HOURS_PER_DAY or HOURS_PER_DAY % check_hours:
            msg = f"check_hours must divide 24, got {check_hours}"
            raise ValueError(msg)
        self._daily = daily
        self._intraday = intraday
        self._lookback = lookback
        self._check_hours = check_hours
        self._check_ms = check_hours * HOUR_MS
        self._machine = TwoSidedChannelStateMachine()
        self._reporter = reporter
        self._cache: dict[str, _CachedTrendSchema] = {}

    async def current(self, symbol: str, now_ms: int) -> DailyTrendSchema | None:
        """State after the last closed check bar; None when it can't be computed."""
        slot_ms = now_ms // self._check_ms * self._check_ms
        cached = self._cache.get(symbol)
        if cached is not None and cached.slot_ms == slot_ms:
            return cached.trend
        try:
            trend = await self._compute(symbol, now_ms)
        except Exception:
            # The trend is one confluence input; without it the signal counts as
            # unavailable and the gates scale down, so the pipeline keeps running.
            logger.exception(
                "Daily trend unavailable for %s", symbol, extra={"symbol": symbol}
            )
            return None
        self._cache[symbol] = _CachedTrendSchema(slot_ms=slot_ms, trend=trend)
        logger.info(
            "Daily trend for %s: %s (upper %s, mid %s, lower %s)",
            symbol,
            trend.state,
            trend.upper,
            trend.mid,
            trend.lower,
        )
        await self._report(symbol, trend, slot_ms + self._check_ms)
        return trend

    async def _report(
        self, symbol: str, trend: DailyTrendSchema, next_check_ms: int
    ) -> None:
        if self._reporter is None:
            return
        try:
            await self._reporter.record_brain_trend(symbol, trend, next_check_ms)
        except Exception:
            # The dashboard is optional; a failed publish must not drop the trend.
            logger.exception(
                "Brain trend report failed for %s", symbol, extra={"symbol": symbol}
            )

    async def _compute(self, symbol: str, now_ms: int) -> DailyTrendSchema:
        daily = await self._daily.closes(symbol, HISTORY_DAYS, now_ms)
        if len(daily) <= self._lookback:
            msg = f"{symbol}: need over {self._lookback} daily closes, got {len(daily)}"
            raise ValueError(msg)
        states = await self._states(symbol, daily, now_ms)
        # Today's checks face the channel of the last ``lookback`` closed days.
        window = daily[-self._lookback :]
        upper, lower = float(window.max()), float(window.min())
        return DailyTrendSchema(
            state=self._label(float(states[-1]) if len(states) else 0.0),
            upper=Decimal(repr(upper)),
            lower=Decimal(repr(lower)),
            mid=Decimal(repr((upper + lower) / 2)),
            lookback=self._lookback,
            check_hours=self._check_hours,
        )

    async def _states(self, symbol: str, daily: np.ndarray, now_ms: int) -> np.ndarray:
        if self._intraday is None:
            days = np.arange(len(daily))
            return self._machine.states(daily, daily, days, self._lookback)
        count = HISTORY_DAYS * DAY_MS // self._check_ms - 1
        bars = await self._intraday.closes(symbol, count, now_ms)
        # daily[-1] is yesterday's close, so daily[i] is day (today - len + i).
        first_day = now_ms // DAY_MS - len(daily)
        bar_days = np.array(bars.open_time_ms, dtype=np.int64) // DAY_MS - first_day
        kept = (bar_days >= 0) & (bar_days <= len(daily))
        return self._machine.states(
            daily, np.array(bars.closes)[kept], bar_days[kept], self._lookback
        )

    @staticmethod
    def _label(state: float) -> DailyTrendState:
        if state == LONG:
            return "LONG"
        if state == SHORT:
            return "SHORT"
        return "FLAT"
