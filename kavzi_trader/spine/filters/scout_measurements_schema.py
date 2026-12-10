from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ScoutMeasurementsSchema(BaseModel):
    """Values the Scout derives once per bar and shares across its checks."""

    regime: str
    price: Decimal
    atr_pct: Decimal | None
    atr_threshold: Decimal
    vol_ratio: Decimal | None
    # BULLISH, BEARISH or NEUTRAL (stack unaligned or spread too thin).
    alignment: str
    rsi: Decimal | None
    percent_b: Decimal | None
    macd_histogram: Decimal | None
    body_ratio: Decimal | None
    price_change_pct: Decimal | None

    model_config = ConfigDict(frozen=True)
