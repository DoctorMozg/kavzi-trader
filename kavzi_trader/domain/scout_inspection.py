from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from kavzi_trader.domain.scout_check import ScoutCheckSchema
from kavzi_trader.domain.scout_reading import ScoutReadingSchema


class ScoutInspectionSchema(BaseModel):
    """Everything the Scout evaluated on one bar, not just the first failure."""

    readings: Annotated[list[ScoutReadingSchema], Field(default_factory=list)]
    # Regime, ATR and volume gates, in the order the verdict applies them.
    gates: Annotated[list[ScoutCheckSchema], Field(default_factory=list)]
    criteria: Annotated[list[ScoutCheckSchema], Field(default_factory=list)]

    model_config = ConfigDict(frozen=True)
