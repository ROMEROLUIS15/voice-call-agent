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

from voice_call_agent.conversation_content.booking_briefing_content import BookingBriefing
from voice_call_agent.conversation_content.parts_of_day import PartOfDay, PartOfDayTexts
from voice_call_agent.conversation_content.unfinished_endings import UnfinishedEndings

DEFAULT_LOCALE = "es"
SUPPORTED_LOCALES = (DEFAULT_LOCALE, "en")
"""The languages a call can be held in: the caller's first turn picks one (`language_lock`)."""
_PACKAGE = __name__.rpartition(".")[0]


class SpokenMoments(BaseModel):
    """How a date and a time are said aloud, in words: the read-back, a day in a tool's result."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numbers: tuple[str, ...] = Field(min_length=60, max_length=60)
    """0 to 59, for minutes and counts."""
    day_numbers: tuple[str, ...] = Field(min_length=32, max_length=32)
    """How the day of the month is said in a date, 1 to 31 (index 0 unused): a cardinal in
    Spanish ("veintisiete"), an ordinal in English ("twenty-seventh")."""
    ordinal_suffixes: tuple[str, ...] = ()
    """Endings a caller may write after a day's number ("26th"): it counts as said."""
    day: str
    day_with_year: str
    """A day that is not in the current year: `{day}` as `day` says it, and `{year}`."""
    year: str
    """A year of this century in words: `{two_digits}`."""
    date: str
    """A date without its weekday: `{day}` and `{month}`."""
    hours: tuple[str, ...] = Field(min_length=12, max_length=12)
    """The hour on a 12-hour clock, with its article; index 0 is twelve."""
    on_the_hour: str
    past_the_hour: str
    minute_names: dict[int, str]
    """Minutes after the hour said by name instead of by number ("media", "oh five")."""
    duration_fractions: dict[int, str]
    """Minutes of a duration said as a fraction of an hour ("y media", "and a half")."""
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
    parts_of_day: dict[PartOfDay, PartOfDayTexts] = Field(min_length=len(PartOfDay))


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
    which_of_two: str  # Asks between two days; takes `{first_day}` and `{second_day}`.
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
    slot_taken: str  # The time was taken before the caller's confirmation.
    day_not_said: str  # The model asked for a day the caller never said.
    changing: str
    """What the code says when the caller changes or hesitates at the read-back: nothing held."""
    backend_unavailable: str
    """What the code says when the scheduling backend does not answer: nothing was booked."""
    offer_way_out: str
    """What the code says after three stalls in a row: try again or reach the business."""
    another_appointment: str  # A caller already booked wants another appointment.
    model_silent: str  # What the code says when the model said nothing.
    not_heard: str  # What the code says when the caller's turn brought no words.
    # A caller who asks for a language: the line of a step without one, after a booking, and
    # when the agent does not speak it.
    language_changed: str
    anything_else: str
    language_unsupported: str
    language_markers: tuple[str, ...]
    """Function words that show a turn is in this language, whatever it was tagged."""
    unfinished_endings: UnfinishedEndings
    # The goodbyes take `{business_name}`: after a booking whose caller needs nothing else, then
    # after the way out or when the caller says nothing.
    goodbye_agreed: str
    goodbye: str
    last_goodbye: str  # Ends a call whose caller spoke over a goodbye.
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
    which_of_two: str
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
    another_appointment: str
    backend_unavailable: str
    offer_way_out: str
    model_silent: str
    not_heard: str
    language_changed: str
    anything_else: str
    language_unsupported: str
    language_markers: tuple[str, ...]
    unfinished_endings: UnfinishedEndings
    goodbye_agreed: str
    goodbye: str
    last_goodbye: str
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
        **dict(phrases),  # Every other fixed phrase, under the same name.
        booking_flow=booking_flow,
    )


def load_supported_contents() -> dict[str, ConversationContent]:
    """Every supported locale's content, by locale. Called once at startup."""
    return {locale: load_conversation_content(locale) for locale in SUPPORTED_LOCALES}
