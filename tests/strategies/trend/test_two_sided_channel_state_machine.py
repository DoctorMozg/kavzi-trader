import numpy as np
import pytest

from kavzi_trader.strategies.trend.two_sided_channel_state_machine import (
    TwoSidedChannelStateMachine,
)

LOOKBACK = 5


@pytest.fixture
def machine() -> TwoSidedChannelStateMachine:
    return TwoSidedChannelStateMachine()


def daily_states(
    machine: TwoSidedChannelStateMachine, closes: list[float]
) -> list[float]:
    """Daily checks: every daily close is also a bar facing the prior days."""
    daily = np.array(closes)
    states = machine.states(daily, daily, np.arange(len(daily)), LOOKBACK)
    return [float(s) for s in states]


class TestTwoSidedChannelStateMachine:
    def test_flat_inside_the_channel(
        self, machine: TwoSidedChannelStateMachine
    ) -> None:
        assert daily_states(machine, [100, 101, 99, 100, 101, 100, 99.5]) == [0.0] * 7

    def test_long_on_breakout_then_flat_below_midpoint(
        self, machine: TwoSidedChannelStateMachine
    ) -> None:
        # Prior 5 closes 100-104 then 110: long. Next channel 101-110, mid 105.5.
        states = daily_states(machine, [100, 101, 102, 103, 104, 110, 106, 105])

        assert states[5:] == [1.0, 1.0, 0.0]

    def test_short_on_breakdown_then_covered_above_midpoint(
        self, machine: TwoSidedChannelStateMachine
    ) -> None:
        # Prior 5 closes 100-104 then 90: short. Next channel 90-103, mid 96.5.
        states = daily_states(machine, [104, 103, 102, 101, 100, 90, 95, 97])

        assert states[5:] == [-1.0, -1.0, 0.0]

    def test_flips_straight_from_long_to_short(
        self, machine: TwoSidedChannelStateMachine
    ) -> None:
        states = daily_states(machine, [100, 101, 102, 103, 104, 110, 80])

        assert states[5:] == [1.0, -1.0]

    def test_rejects_mismatched_bar_days(
        self, machine: TwoSidedChannelStateMachine
    ) -> None:
        with pytest.raises(ValueError, match="bar days"):
            machine.states(np.ones(10), np.ones(3), np.arange(2), LOOKBACK)
