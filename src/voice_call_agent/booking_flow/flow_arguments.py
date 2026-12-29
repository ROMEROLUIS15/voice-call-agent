"""The arguments of each booking function, defined once: the schema the model receives is
generated from them, and the code validates every call against them.

`extra="forbid"`: an argument the function does not take, such as a business id the model made
up, makes the call invalid instead of travelling with it (constitution §15).

Descriptions are in English: they describe an interface to the model, not what it says to the
caller; what each step asks for is in the locale's booking flow texts. The names of a day go in
the caller's own words and language, which the code reads with the call's locale: their examples
are in every language the agent speaks (ADR 0021).
"""

from collections.abc import Mapping
from datetime import time
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    WithJsonSchema,
    field_validator,
)

from voice_call_agent.conversation_content.parts_of_day import PartOfDay

ClockTime = Annotated[time, WithJsonSchema({"type": "string"})]
"""A time as HH:MM, checked by the code, not by the schema: a provider that validates tool calls
against the schema ends the turn on a mismatch (a `format`, a `pattern`, an `enum`) and the agent
falls silent (manifest §10). The code answers `invalid_arguments` instead and the model corrects
itself."""


def _a_day_of_a_month(number: int) -> int:
    if not 1 <= number <= 31:
        raise ValueError("not a day of a month")
    return number


DayNumber = Annotated[int, AfterValidator(_a_day_of_a_month), WithJsonSchema({"type": "integer"})]
"""A day of a month, 1 to 31, checked by the code for the same reason."""


ClientName = Annotated[str, Field(min_length=1, max_length=120)]
"""The first and last name of the person the appointment is for."""

_NAME_IF_SAID = (
    "The first and last name of the person the appointment is for, only if the caller already "
    "said both: the system then proposes the booking at once instead of asking for the name."
)


class _Arguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CheckAvailabilityArguments(_Arguments):
    """The day as the caller said it: the code works the date out, never the model (ADR 0019)."""

    service_id: str = Field(description="The service's id, from the brackets in the service list.")
    relative_day: str | None = Field(
        default=None,
        description=(
            "today, tomorrow or day_after_tomorrow, when the caller named the day that way "
            "(hoy, mañana, pasado mañana / today, tomorrow, the day after tomorrow)."
        ),
    )
    next_week: bool | None = Field(
        default=None,
        description=(
            "true when the caller said the weekday is next week's (\"el miércoles de la semana "
            'que viene" / "Wednesday next week"); a weekday alone is the next one from '
            "tomorrow on."
        ),
    )
    weekday: str | None = Field(
        default=None,
        description=(
            "The weekday the caller named for this day in their latest words, in the caller's "
            "own words and language (lunes, martes… / Monday, Tuesday…), as they said it, even "
            "if it does not match the date; the system checks them."
        ),
    )
    day_number: DayNumber | None = Field(
        default=None,
        description="The day of the month the caller named for this day, if they named one.",
    )
    month: str | None = Field(
        default=None,
        description=(
            "The month the caller named for this day, in the caller's own words and language "
            "(enero, febrero… / January, February…), as they said it."
        ),
    )
    start: ClockTime | None = Field(
        default=None, description="The time the caller asked for, as HH:MM, if they named one."
    )
    client_name: ClientName | None = Field(default=None, description=_NAME_IF_SAID)
    in_addition: bool | None = Field(
        default=None,
        description=(
            'true when the caller wants this service besides the one being booked ("y también '
            'una manicura"), not instead of it: the system books it next. false only when the '
            "caller leaves the one being booked for this one. Leave it out to move a service "
            "already waiting to another day or time: it keeps waiting."
        ),
    )


class SelectStartArguments(_Arguments):
    start: ClockTime = Field(description="One of the free start times offered, as HH:MM.")
    client_name: ClientName | None = Field(default=None, description=_NAME_IF_SAID)


class SayFreeTimesArguments(_Arguments):
    """A part of the day. A string, not an enum, for the reason above."""

    part_of_day: str | None = Field(
        default=None,
        description=(
            "morning, afternoon or evening, only when the caller asks about that part of the "
            "day (mañana, tarde, noche / morning, afternoon, evening)."
        ),
    )

    @field_validator("part_of_day")
    @classmethod
    def _a_part(cls, name: str | None, info: ValidationInfo) -> str | None:
        """The part named, as `PartOfDay` spells it: the context holds each locale's names."""
        if name is None:
            return None
        names: Mapping[str, str] = info.context or {}
        said = name.strip().casefold()
        return PartOfDay(names.get(said, said)).value


class ProposeBookingArguments(_Arguments):
    client_name: ClientName = Field(
        description="The first and last name of the person the appointment is for."
    )


class ChangeLanguageArguments(_Arguments):
    """The language the caller asked to speak. A string, not an enum, for the reason above."""

    language: str = Field(
        min_length=2,
        max_length=20,
        description="The two-letter code of the language the caller asked for: es, en, fr…",
    )
