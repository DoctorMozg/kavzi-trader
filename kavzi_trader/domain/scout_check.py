from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ScoutCheckSchema(BaseModel):
    """One Scout gate or pattern criterion and whether it passed this bar."""

    name: Annotated[str, Field(..., min_length=1)]
    passed: Annotated[bool, Field(...)]
    # The measured values when it passed or failed on them, else the requirement.
    detail: Annotated[str, Field(...)]

    model_config = ConfigDict(frozen=True)
