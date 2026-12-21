from decimal import Decimal

from kavzi_trader.domain.scout_check import ScoutCheckSchema
from kavzi_trader.domain.scout_reading import ScoutReadingSchema
from kavzi_trader.spine.filters.scout_config import ScoutConfigSchema
from kavzi_trader.spine.filters.scout_measurements_schema import (
    ScoutMeasurementsSchema,
)

_NA = "n/a"


def _fmt(value: Decimal | None, places: int = 2) -> str:
    return _NA if value is None else f"{value:.{places}f}"


class ScoutInspector:
    """Describes a Scout bar for the dashboard: readings, gates, requirements."""

    def __init__(self, config: ScoutConfigSchema) -> None:
        self._cfg = config

    def readings(self, m: ScoutMeasurementsSchema) -> list[ScoutReadingSchema]:
        values = {
            "Price": f"{m.price}",
            "Volatility regime": m.regime,
            "ATR %": f"{_fmt(m.atr_pct, 3)} (threshold {_fmt(m.atr_threshold, 3)})",
            "Volume ratio": _fmt(m.vol_ratio),
            "EMA 20/50/200": m.alignment,
            "RSI 14": _fmt(m.rsi, 1),
            "Bollinger %B": _fmt(m.percent_b),
            "MACD histogram": _fmt(m.macd_histogram, 4),
            "Last candle body": _fmt(m.body_ratio),
            "Window change %": _fmt(m.price_change_pct),
        }
        return [ScoutReadingSchema(name=k, value=v) for k, v in values.items()]

    def gates(
        self, m: ScoutMeasurementsSchema, failures: list[str | None]
    ) -> list[ScoutCheckSchema]:
        """``failures`` holds each gate's rejection reason, None when it passed."""
        regime, atr, volume = failures
        cfg = self._cfg
        passing = {
            "Volatility regime": f"{m.regime} allows trading",
            "ATR not compressed": (
                f"ATR {_fmt(m.atr_pct, 3)}% >= {_fmt(m.atr_threshold, 3)}%"
                if m.atr_pct is not None
                else "ATR unavailable, gate skipped"
            ),
            "Volume floor": (
                f"ratio {_fmt(m.vol_ratio)} >= {cfg.vol_ratio_hard_skip}"
                if m.vol_ratio is not None
                else "volume unavailable, gate skipped"
            ),
        }
        return [
            ScoutCheckSchema(name=name, passed=reason is None, detail=reason or ok)
            for (name, ok), reason in zip(
                passing.items(), [regime, atr, volume], strict=True
            )
        ]

    def requirement(self, pattern: str) -> str:
        """What a pattern criterion needs, from the configured thresholds."""
        cfg = self._cfg
        requirements = {
            "BREAKOUT": (
                f"volume ratio >= {cfg.breakout_vol_ratio_min} and %B >= "
                f"{1 + cfg.breakout_percent_b_margin_min} or <= "
                f"{-cfg.breakout_percent_b_margin_min}"
            ),
            "TREND_CONTINUATION": (
                f"EMAs aligned, RSI {cfg.trend_rsi_low}-{cfg.trend_rsi_high}, "
                f"volume ratio >= {cfg.trend_vol_ratio_min}, recent closes agree"
            ),
            "REVERSAL": (
                f"RSI < {cfg.reversal_rsi_oversold} or > "
                f"{cfg.reversal_rsi_overbought}, and %B < "
                f"{cfg.reversal_percent_b_lower} or > {cfg.reversal_percent_b_upper}"
            ),
            "VOLUME_SPIKE": (
                f"volume ratio >= {cfg.volume_spike_ratio_min}, body >= "
                f"{cfg.volume_spike_body_ratio_min} of range, plus EMA, RSI or %B "
                "support"
            ),
            "MOMENTUM_SHIFT": (
                f"MACD histogram against the previous "
                f"{cfg.momentum_min_candles - 1} candle(s)"
            ),
            "TREND_PULLBACK": (
                f"EMAs aligned, window change >= {cfg.pullback_price_change_min}% "
                "their way, recent closes agree"
            ),
        }
        return f"needs {requirements[pattern]}"
