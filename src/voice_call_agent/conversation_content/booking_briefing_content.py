"""How the booking prompt states a business: its date, hours, services and the register the
model keeps with the caller, in the locale's words (`<locale>/phrases.toml`)."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Register(StrEnum):
    """How the caller is addressed, as the business's greeting does."""

    INFORMAL = "informal"
    FORMAL = "formal"


class DayWords(BaseModel):
    """The words around a day that tell which day the caller means (ADR 0019)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    correction: tuple[str, ...]
    """Between two days, the second replaces the first."""
    negation: tuple[str, ...]
    """Right before a day or week, it is not the one wanted."""
    another: tuple[str, ...]
    """The turn asks for something else besides: its day corrects nothing."""
    negation_after: tuple[str, ...]
    """Right after a day or time, it is ruled out."""
    limits: tuple[str, ...]
    """A day after one of these is a limit ("until Friday")."""
    other_matters: tuple[str, ...]
    """A clause with one of these is about something else than the appointment."""
    opening_question: tuple[str, ...]
    """The turn asks when the business opens: its day corrects nothing."""
    glue: tuple[str, ...]
    """Words that may stand inside one day ("el 3 de mayo") or between a negation and it."""
    date_words: tuple[str, ...]
    """Before a number, it is a day of the month."""
    not_a_day_after: tuple[str, ...]
    """After one of these a relative day is not one ("la mañana" is the morning)."""
    filler_days: tuple[str, ...]
    """Relative days said in passing: they never correct a day."""
    first_choice: tuple[str, ...]
    """The first of two days the code asked about."""
    second_choice: tuple[str, ...]
    this_week: tuple[str, ...]
    """This week's day, answering which of the two weeks."""
    not_a_date_before: tuple[str, ...]
    """A number followed by one of these is a time, a quantity or a choice."""


class TimeWords(BaseModel):
    """The words around a number that tell which time of day the caller said (ADR 0019)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    am: tuple[str, ...]
    pm: tuple[str, ...]
    night: tuple[str, ...]
    """Makes an hour an evening one, and twelve midnight."""
    noon: tuple[str, ...]
    one: tuple[str, ...]
    """One o'clock, said as no number is ("a la una")."""
    leads: tuple[str, ...]
    """A number after one of these is a time."""
    follows: tuple[str, ...]
    """A number before one of these is a time."""
    past: tuple[str, ...]
    """Between the hour and the minutes past it ("tres y media")."""
    to: tuple[str, ...]
    """Between the hour and the minutes to it ("cuatro menos cuarto")."""
    past_before: tuple[str, ...]
    """Between the minutes and the hour they are past ("half past ten")."""
    to_before: tuple[str, ...]
    """Between the minutes and the hour they are to ("quarter to four")."""
    fractions: dict[str, int]
    units: tuple[str, ...]
    """A number before one of these is a length of time, a count or a price."""
    hours: tuple[str, ...]
    """A number before one of these, with no lead, is a length of time."""
    people: tuple[str, ...]
    """A number after one of these counts people."""
    earliest: tuple[str, ...]
    second: tuple[str, ...]
    third: tuple[str, ...]
    latest: tuple[str, ...]
    that_one: tuple[str, ...]
    """The one time offered."""
    of_before: tuple[str, ...]
    """Between a fraction and the hour it is to ("quarter of three")."""
    counters: tuple[str, ...]
    """A plural after a number after one of these is counted ("my 2 kids")."""
    not_counted: tuple[str, ...]
    """Words ending like a plural that are not counted."""
    middle: tuple[str, ...]
    part_am: tuple[str, ...]
    """The one offered in the morning."""
    part_pm: tuple[str, ...]
    yes: tuple[str, ...]
    """Agreement, accepted when one time was offered."""
    courtesy: tuple[str, ...]
    """Words that may stand with a yes."""
    name_leads: tuple[str, ...]
    """A clause that starts with one of these gives the caller's name."""
    bounds: tuple[str, ...]
    """A time after one of these is a limit ("after three"), not the time wanted."""
    either: tuple[str, ...]
    """Times joined by one of these are alternatives: none is chosen yet."""


class BookingBriefing(BaseModel):
    """How the booking prompt states a business's date, opening hours and services."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    weekdays: tuple[str, ...] = Field(min_length=7, max_length=7)
    """Monday first, as `date.weekday()` counts."""
    months: tuple[str, ...] = Field(min_length=12, max_length=12)
    relative_days: dict[str, tuple[str, ...]]
    """The ways a caller says `today`, `tomorrow` and `day_after_tomorrow`."""
    next_week: tuple[str, ...]
    """The ways a caller says a weekday is next week's, not the coming one."""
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
    register_words: dict[Register, tuple[str, ...]]
    """The greeting's words that mark each register, lowercase."""
    address: "Address"
    """What the prompt says about the register the model keeps."""
    day_words: DayWords
    time_words: TimeWords


class Address(BaseModel):
    """The prompt's sentence on the register: for tú, for usted, and for a greeting that shows
    neither or both, where the model follows the greeting itself."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    informal: str
    formal: str
    inferred: str

    def said(self, register: Register | None) -> str:
        if register is None:
            return self.inferred
        return self.informal if register is Register.INFORMAL else self.formal


BookingBriefing.model_rebuild()
