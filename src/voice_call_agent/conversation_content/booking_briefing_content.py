"""How the booking prompt states a business: its date, hours, services and the register the
model keeps with the caller, in the locale's words (`<locale>/phrases.toml`)."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Register(StrEnum):
    """How the caller is addressed, as the business's greeting does."""

    INFORMAL = "informal"
    FORMAL = "formal"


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
