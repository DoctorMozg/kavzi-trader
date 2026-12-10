from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

DailyTrendState = Literal["LONG", "FLAT", "SHORT"]


class DailyTrendSchema(BaseModel):
    """Two-sided daily Donchian state with the levels that move it, for the Brain."""

    state: Annotated[DailyTrendState, Field(...)]
    # Channel of the previous ``lookback`` daily closes: a close above ``upper``
    # goes LONG, below ``lower`` goes SHORT, and crossing ``mid`` back goes FLAT.
    upper: Annotated[Decimal, Field(..., gt=0)]
    lower: Annotated[Decimal, Field(..., gt=0)]
    mid: Annotated[Decimal, Field(..., gt=0)]
    lookback: Annotated[int, Field(..., ge=1)]
    check_hours: Annotated[int, Field(..., ge=1, le=24)]

    model_config = ConfigDict(frozen=True)
