"""Load the caller-facing content of a locale.

Code is English; what the agent says to the caller lives in `<locale>/system_prompt.md`,
`<locale>/booking_prompt.md`, `<locale>/booking_flow.toml` and `<locale>/phrases.toml` next to
this module (constitution: language policy).
"""

import hashlib
import tomllib
from importlib import resources
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

DEFAULT_LOCALE = "es"
_PACKAGE = __name__.rpartition(".")[0]


class BookingBriefing(BaseModel):
    """How the booking prompt states a business's date, opening hours and services."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    weekdays: tuple[str, ...] = Field(min_length=7, max_length=7)
    """Monday first, as `date.weekday()` counts."""
    months: tuple[str, ...] = Field(min_length=12, max_length=12)
    relative_days: dict[str, tuple[str, ...]]
    """The ways a caller says `today`, `tomorrow` and `day_after_tomorrow`."""
    first_of_month: str
    """How a caller names the first day of a month, besides its number."""
    today: str
    open_day: str
    closed_day: str
    service: str
    price: str
    """Takes `{price}` and `{currency}`, the currency's name from `currencies`."""
    no_price: str
    """For a service whose business publishes no price."""
    currencies: dict[str, str]
    """How each ISO 4217 code is said; a code missing here is said as the code."""


class SpokenMoments(BaseModel):
    """How a date and a time are said aloud, in words: the read-back, a day in a tool's result."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numbers: tuple[str, ...] = Field(min_length=60, max_length=60)
    """0 to 59, for day numbers and minutes."""
    day: str
    hours: tuple[str, ...] = Field(min_length=12, max_length=12)
    """The hour on a 12-hour clock, with its article; index 0 is twelve."""
    on_the_hour: str
    past_the_hour: str
    minute_names: dict[int, str]
    """Minutes said by name instead of by number (a quarter, a half)."""
    day_parts: tuple[tuple[int, str], ...] = Field(min_length=1)
    """The part of the day from each hour on, in order; the first starts at hour 0."""
    one_hour: str
    some_hours: str
    """Two hours or more: `{hours}` in words."""
    some_minutes: str
    """`{minutes}` in words."""
    hours_and_minutes: str
    """A duration of hours and minutes: `{hours}` and `{minutes}` already said."""

    @model_validator(mode="after")
    def _every_hour_has_a_day_part(self) -> Self:
        starts = [start for start, _ in self.day_parts]
        if starts[0] != 0 or starts != sorted(set(starts)) or starts[-1] > 23:
            raise ValueError("day parts start at hour 0 and go up within the day")
        return self


class BookingTasks(BaseModel):
    """What the model does at each step of the booking flow (ADR 0019)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request: str
    which_day: str
    """Takes `{said_day}`, `{said_date}`, `{weekday_day}` and `{weekday_date}`."""
    choose_time: str
    """Takes `{service_name}`, `{day}`, `{free_times}` and `{requested}`."""
    name: str
    """Takes `{service_name}`, `{day}` and `{time}`."""
    confirm: str
    booked: str
    not_booked: str
    offer_way_out: str
    end: str


class RequestedTimeTexts(BaseModel):
    """Why the time the caller asked for is not offered, one text per `Unavailable` reason.

    Each takes `{time}`, `{duration}` (minutes), `{opens}`, `{closes}` and `{latest}`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    outside_hours: str
    ends_after_closing: str
    off_interval: str
    does_not_fit: str
    taken: str


class SaidReasons(BaseModel):
    """Why the time the caller asked for is not offered, as the code says it to the caller.

    Each takes `{time}`, `{duration}` (in words), `{opens}`, `{closes}`, `{latest}` (the latest
    start the hours allow) and `{nearest}` (the offered starts around the time asked for).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    outside_hours: str
    ends_after_closing: str
    off_interval: str
    does_not_fit: str
    taken: str


class SaidTimes(BaseModel):
    """How the code says the free times to the caller on entering the choose_time step."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    offer: str
    """Takes `{reason}`, `{day}` and `{times}`."""
    free_time: str
    """Takes `{time}`."""
    free_range: str
    """Takes `{first}` and `{last}`."""
    last_joiner: str
    """Between the last two times said."""
    more: str
    """After the times said when more are free."""
    reasons: SaidReasons


class BookingChoices(BaseModel):
    """How the choose_time task says the free times: ranges of starts, or single starts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    free_time: str
    """Takes `{spoken}` and `{clock}`."""
    free_range: str
    """Takes `{first}`, `{first_clock}`, `{last}` and `{last_clock}`."""
    interval: str
    """Takes `{minutes}`."""
    requested: RequestedTimeTexts
    said: SaidTimes


class BookingFlowTexts(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tasks: BookingTasks
    choices: BookingChoices


class ConversationContent(BaseModel):
    """Prompts and fixed phrases of one locale."""

    model_config = ConfigDict(frozen=True)

    locale: str
    system_prompt: str
    """For calls without a scheduling backend: the agent converses and books nothing."""
    booking_prompt: str
    """For calls whose business the backend resolved; filled in by `business_briefing`."""
    greeting: str
    business_greeting: str
    """Takes `{business_name}`."""
    name_ask: str
    """What the code asks once a time is chosen and the name is not known yet."""
    which_day: str
    """What the code asks when the weekday named does not match the date; takes `{date}`,
    `{weekday}`, `{said_day}` and `{weekday_day}`."""
    read_back: str
    """The proposal as the code reads it back before the caller's yes (ADR 0019)."""
    read_back_then: str
    """The read-back while other services wait for this one; also takes `{next}`."""
    waiting_on_another_day: str
    """A waiting service in `{next}` with its own day: `{service}` and `{day}`."""
    read_back_again: str
    """Said before reading the proposal back again, when the caller spoke over it."""
    read_back_question: str
    """The question after the read-back, spoken apart from its facts."""
    booked: str
    """What the code says once the backend booked it; takes `{day}` and `{time}`."""
    booked_next: str
    """What the code says once a booking is done and another service waits; takes `{service}`,
    `{day}`, `{time}` and `{next}`."""
    closed_day: str
    """What the code says when the business does not open that day; takes `{day}`."""
    no_free_starts: str
    """What the code says when that day has no free start left; takes `{day}`."""
    slot_taken: str
    """What the code says when the time was taken before the caller's confirmation."""
    day_not_said: str
    """What the code says when the model asked for a day the caller never said."""
    changing: str
    """What the code says when the caller changes or hesitates at the read-back: nothing held."""
    backend_unavailable: str
    """What the code says when the scheduling backend does not answer: nothing was booked."""
    offer_way_out: str
    """What the code says after three stalls in a row: try again or reach the business."""
    model_silent: str
    """What the code says when the model said nothing."""
    goodbye: str
    """The last line of a call the caller chose to end after the way out."""
    booking_briefing: BookingBriefing
    spoken_moments: SpokenMoments
    booking_flow: BookingFlowTexts

    @property
    def version(self) -> str:
        """Content hash recorded in every call trace; any edit to a prompt or phrase changes it."""
        canonical = self.model_dump_json()
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        return f"{self.locale}-{digest[:12]}"


class _Phrases(BaseModel):
    greeting: str
    business_greeting: str
    """Takes `{business_name}`."""
    name_ask: str
    which_day: str
    read_back: str
    read_back_then: str
    waiting_on_another_day: str
    read_back_again: str
    read_back_question: str
    booked: str
    booked_next: str
    closed_day: str
    no_free_starts: str
    slot_taken: str
    day_not_said: str
    changing: str
    backend_unavailable: str
    offer_way_out: str
    model_silent: str
    goodbye: str
    booking_briefing: BookingBriefing
    spoken_moments: SpokenMoments


class UnsupportedLocaleError(Exception):
    """There is no complete content for the requested locale."""


def load_conversation_content(locale: str = DEFAULT_LOCALE) -> ConversationContent:
    """Read the locale's resources. Called once at startup, never on the event loop of a call."""
    root = resources.files(_PACKAGE) / locale
    try:
        system_prompt = (root / "system_prompt.md").read_text(encoding="utf-8").strip()
        booking_prompt = (root / "booking_prompt.md").read_text(encoding="utf-8").strip()
        phrases = _Phrases.model_validate(
            tomllib.loads((root / "phrases.toml").read_text(encoding="utf-8"))
        )
        booking_flow = BookingFlowTexts.model_validate(
            tomllib.loads((root / "booking_flow.toml").read_text(encoding="utf-8"))
        )
    except (FileNotFoundError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise UnsupportedLocaleError(f"Incomplete conversation content for '{locale}'") from error
    return ConversationContent(
        locale=locale,
        system_prompt=system_prompt,
        booking_prompt=booking_prompt,
        greeting=phrases.greeting,
        business_greeting=phrases.business_greeting,
        name_ask=phrases.name_ask,
        which_day=phrases.which_day,
        read_back=phrases.read_back,
        read_back_then=phrases.read_back_then,
        waiting_on_another_day=phrases.waiting_on_another_day,
        read_back_again=phrases.read_back_again,
        read_back_question=phrases.read_back_question,
        booked=phrases.booked,
        booked_next=phrases.booked_next,
        closed_day=phrases.closed_day,
        no_free_starts=phrases.no_free_starts,
        slot_taken=phrases.slot_taken,
        day_not_said=phrases.day_not_said,
        changing=phrases.changing,
        backend_unavailable=phrases.backend_unavailable,
        offer_way_out=phrases.offer_way_out,
        model_silent=phrases.model_silent,
        goodbye=phrases.goodbye,
        booking_briefing=phrases.booking_briefing,
        spoken_moments=phrases.spoken_moments,
        booking_flow=booking_flow,
    )
