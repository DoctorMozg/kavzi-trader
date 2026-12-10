from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ScoutReadingSchema(BaseModel):
    """One input the Scout looked at, formatted for display."""

    name: Annotated[str, Field(..., min_length=1)]
    value: Annotated[str, Field(...)]

    model_config = ConfigDict(frozen=True)
