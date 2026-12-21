import numpy as np

from kavzi_trader.strategies.trend.donchian_trend_signal import DonchianTrendSignal

LONG = 1.0
FLAT = 0.0
SHORT = -1.0


class TwoSidedChannelStateMachine:
    """Long/flat/short state of a daily Donchian channel with midpoint exits.

    A close above the channel high goes long and a close below its low goes
    short; either side goes flat when a close crosses back over the midpoint.
    """

    def states(
        self,
        daily_closes: np.ndarray,
        bar_closes: np.ndarray,
        bar_days: np.ndarray,
        lookback: int,
    ) -> np.ndarray:
        """State after each bar close, oldest first; see ChannelStateMachine."""
        if bar_closes.shape != bar_days.shape:
            msg = f"{bar_closes.shape} bar closes but {bar_days.shape} bar days"
            raise ValueError(msg)
        channel = DonchianTrendSignal.channel(np.append(daily_closes, np.nan), lookback)
        upper = channel.upper[bar_days]
        lower = channel.lower[bar_days]
        mid = (upper + lower) / 2
        states = np.zeros(len(bar_closes))
        current = FLAT
        for b, price in enumerate(bar_closes):
            # NaN levels compare False and leave the state alone.
            if price > upper[b]:
                current = LONG
            elif price < lower[b]:
                current = SHORT
            elif (current == LONG and price < mid[b]) or (
                current == SHORT and price > mid[b]
            ):
                current = FLAT
            states[b] = current
        return states
