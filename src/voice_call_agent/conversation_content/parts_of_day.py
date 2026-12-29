"""The parts of the day a caller asks about, in one locale's words (`<locale>/booking_flow.toml`).

Where one ends and the next begins is not stated here: it follows the locale's `day_parts`, so
what is filtered as the morning is what is said as the morning.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class PartOfDay(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


class PartOfDayTexts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    names: tuple[str, ...]
    """How the model may name it besides the value of `PartOfDay`, in this locale."""
    day_parts: tuple[str, ...] = Field(min_length=1)
    """The labels of the spoken `day_parts` that belong to it."""
    none_free: str
    """Said before the free times there are, when none is in this part."""
