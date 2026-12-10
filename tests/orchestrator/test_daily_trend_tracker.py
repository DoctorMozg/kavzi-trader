from decimal import Decimal

import numpy as np
import pytest

from kavzi_trader.domain.daily_trend import DailyTrendSchema
from kavzi_trader.orchestrator.providers.daily_trend_tracker import (
    DAY_MS,
    DailyTrendTracker,
)
from kavzi_trader.strategies.trend.intraday_closes_schema import (
    IntradayClosesSchema,
)

NOW_MS = 20_000 * DAY_MS + 7 * 3_600_000  # 07:00 UTC, inside the 06:00 slot
LOOKBACK = 5
SIX_HOURS_MS = 6 * 3_600_000


class FakeDaily:
    def __init__(self, closes: list[float]) -> None:
        self.closes_list = closes
        self.calls = 0
        self.error: Exception | None = None

    async def closes(self, symbol: str, days: int, now_ms: int) -> np.ndarray:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return np.array(self.closes_list[-days:])


class FakeSixHour:
    """Four 6h bars per past day at that day's close, then today's bars."""

    def __init__(self, daily: FakeDaily, today: list[float]) -> None:
        self.daily = daily
        self.today = today

    async def closes(
        self, symbol: str, count: int, now_ms: int
    ) -> IntradayClosesSchema:
        past = self.daily.closes_list
        first_day_ms = (now_ms // DAY_MS - len(past)) * DAY_MS
        closes = [c for c in past for _ in range(4)] + self.today
        return IntradayClosesSchema(
            open_time_ms=[first_day_ms + i * SIX_HOURS_MS for i in range(len(closes))],
            closes=closes,
        )


class RecordingReporter:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str, int]] = []

    async def record_brain_trend(
        self, symbol: str, trend: DailyTrendSchema, next_check_ms: int
    ) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.calls.append((symbol, trend.state, next_check_ms))


@pytest.fixture
def daily() -> FakeDaily:
    # Last 5 closed days span 101-105: channel upper 105, lower 101, mid 103.
    return FakeDaily([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])


class TestDailyTrendTracker:
    async def test_reports_levels_of_the_last_lookback_days(
        self, daily: FakeDaily
    ) -> None:
        tracker = DailyTrendTracker(daily, None, LOOKBACK, 24)

        trend = await tracker.current("BTCUSDT", NOW_MS)

        assert trend is not None
        assert trend.state == "LONG"  # 105 closed above the prior 100-104
        assert (trend.upper, trend.mid, trend.lower) == (
            Decimal("105.0"),
            Decimal("103.0"),
            Decimal("101.0"),
        )

    async def test_six_hour_close_below_the_low_goes_short(
        self, daily: FakeDaily
    ) -> None:
        tracker = DailyTrendTracker(daily, FakeSixHour(daily, [100.5]), LOOKBACK, 6)

        trend = await tracker.current("BTCUSDT", NOW_MS)

        assert trend is not None
        assert trend.state == "SHORT"

    async def test_six_hour_close_inside_keeps_the_daily_state(
        self, daily: FakeDaily
    ) -> None:
        tracker = DailyTrendTracker(daily, FakeSixHour(daily, [104.0]), LOOKBACK, 6)

        trend = await tracker.current("BTCUSDT", NOW_MS)

        assert trend is not None
        assert trend.state == "LONG"

    async def test_recomputes_only_once_per_check_slot(self, daily: FakeDaily) -> None:
        tracker = DailyTrendTracker(daily, None, LOOKBACK, 6)

        await tracker.current("BTCUSDT", NOW_MS)
        await tracker.current("BTCUSDT", NOW_MS + 3_600_000)
        await tracker.current("BTCUSDT", NOW_MS + 6 * 3_600_000)

        assert daily.calls == 2

    async def test_fetch_failure_reports_unavailable_and_retries(
        self, daily: FakeDaily
    ) -> None:
        tracker = DailyTrendTracker(daily, None, LOOKBACK, 6)
        daily.error = ConnectionError("binance down")

        assert await tracker.current("BTCUSDT", NOW_MS) is None
        daily.error = None
        assert await tracker.current("BTCUSDT", NOW_MS) is not None

    async def test_too_little_history_is_unavailable(self) -> None:
        tracker = DailyTrendTracker(FakeDaily([1.0, 2.0]), None, LOOKBACK, 6)

        assert await tracker.current("NEWUSDT", NOW_MS) is None

    async def test_reports_each_new_slot_once_with_its_next_check(
        self, daily: FakeDaily
    ) -> None:
        reporter = RecordingReporter()
        tracker = DailyTrendTracker(daily, None, LOOKBACK, 6, reporter=reporter)

        await tracker.current("BTCUSDT", NOW_MS)
        await tracker.current("BTCUSDT", NOW_MS + 3_600_000)

        slot_ms = NOW_MS // (6 * 3_600_000) * (6 * 3_600_000)
        assert reporter.calls == [("BTCUSDT", "LONG", slot_ms + 6 * 3_600_000)]

    async def test_failed_report_still_returns_the_trend(
        self, daily: FakeDaily
    ) -> None:
        reporter = RecordingReporter(fail=True)
        tracker = DailyTrendTracker(daily, None, LOOKBACK, 6, reporter=reporter)

        assert await tracker.current("BTCUSDT", NOW_MS) is not None

    def test_rejects_check_hours_that_do_not_divide_a_day(
        self, daily: FakeDaily
    ) -> None:
        with pytest.raises(ValueError, match="divide 24"):
            DailyTrendTracker(daily, None, LOOKBACK, 5)
