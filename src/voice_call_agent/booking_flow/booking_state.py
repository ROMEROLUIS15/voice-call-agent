"""What one call holds while it books: the slot or the times being chosen, and the services the
caller asked for that wait for the one being booked."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, time

from voice_call_agent.conversation_content.parts_of_day import PartOfDay
from voice_call_agent.scheduling_backend.scheduling_models import OpeningHours, ServiceOffering
from voice_call_agent.write_guards.booking_guard import Proposed


@dataclass(frozen=True)
class Slot:
    """A service, day and start time the backend offered for this call."""

    service: ServiceOffering
    day: date
    start: time


@dataclass(frozen=True)
class AskedAgain:
    """The last time the caller asked for the free times: what the code answered."""

    part: PartOfDay | None
    skipped: frozenset[time]
    """The starts this answer leaves out of a long list: said before, to the same question."""
    heard: frozenset[time]
    """Every start said so far, this answer's included."""
    said: tuple[time, ...]
    """The starts this answer says: what "the first one" then refers to."""


@dataclass(frozen=True)
class TimeChoice:
    """The free starts of a day the caller chooses from, and the start asked for if taken."""

    service: ServiceOffering
    day: date
    starts: list[time]
    taken: time | None
    offered_at_turn: int
    hours: OpeningHours | None
    """The day's opening hours, to say why `taken` is not offered."""
    """The caller's turns when the starts were offered: a start is chosen only after another."""
    again: AskedAgain | None = None


@dataclass(frozen=True)
class PendingRequest:
    """A service the caller asked for besides the one being booked: the code books it next."""

    service: ServiceOffering
    day: date
    start: time | None
    client_name: str | None


def renamed(proposal: Proposed | None, slot: Slot | None, locale: str) -> Proposed | None:
    """The pending proposal with its service named as a call in `locale` says it: the call's
    language can change between the proposal and the caller's yes. What is booked does not."""
    if proposal is None or slot is None:
        return proposal
    return proposal.model_copy(update={"service_name": slot.service.name_in(locale)})


def joins_the_request(
    request: str | None,
    service_id: str,
    same_turn: bool,
    waiting: Sequence[PendingRequest],
    in_addition: bool | None,
) -> bool:
    """Whether a service asked for waits for the request being booked instead of replacing it.

    A different service waits when it is asked for in the same response as the request, said
    to be besides it, or already waiting: asked for again, it is being moved to another day or
    time, and the one being booked is kept. From a later turn, only `in_addition` false (the
    caller leaves the one being booked for it) or a service not waiting replaces the request.
    The request lasts until it is booked or replaced: a change at the read-back clears its
    time, not the request.
    """
    if request is None or service_id == request:
        return False
    already_waiting = any(pending.service.id == service_id for pending in waiting)
    return same_turn or bool(in_addition) or (already_waiting and in_addition is None)
