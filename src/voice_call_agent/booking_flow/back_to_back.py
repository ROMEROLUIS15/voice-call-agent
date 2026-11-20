"""The start of a second service of the same caller on the same day, as close to the first as
the schedule allows: a service waiting for the first, or asked for once the first is booked.

The free starts come from the scheduling backend, which already leaves out every start whose
service would overlap another booking or end after closing: another caller's booking is never
moved. Each service lasts what its catalog entry says.
"""

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta

from voice_call_agent.scheduling_backend.scheduling_models import (
    AvailabilityResult,
    AvailableSlots,
    ServiceOffering,
)
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend

_ANY_DAY = date(2000, 1, 1)
"""Only the time of day matters: the two services are on the same day."""


def back_to_back_start(
    free: Sequence[time], first_start: time, first_minutes: int, second_minutes: int
) -> time | None:
    """Right after the first, else right before it, else the nearest free start after it, else
    the latest before it; `None` when the day has no free start."""
    after = _shifted(first_start, first_minutes)
    before = _shifted(first_start, -second_minutes)
    if after in free:
        return after
    if before in free:
        return before
    later = [start for start in free if start > first_start]
    if later:
        return min(later)
    earlier = [start for start in free if start < first_start]
    return max(earlier) if earlier else None


def _shifted(moment: time, minutes: int) -> time:
    return (datetime.combine(_ANY_DAY, moment) + timedelta(minutes=minutes)).time()


async def start_next_to(
    backend: SchedulingBackend,
    call_id: str,
    done: tuple[ServiceOffering, date, time],
    service: ServiceOffering,
    day: date,
    asked: time | None,
) -> tuple[time | None, AvailabilityResult | None]:
    """The start for `service` on `day`, and the availability read for it, if any.

    On the day of the booking `done` (its service, day and start) and with no other time asked,
    the start as close to it as the schedule allows; on another day or at another time, the
    time asked, untouched.
    """
    first, done_day, done_start = done
    if day != done_day or asked not in (None, done_start):
        return asked, None
    known = await backend.availability(call_id, service.id, day)
    if not isinstance(known, AvailableSlots):
        return asked, known
    closest = back_to_back_start(known.slots, done_start, first.duration_min, service.duration_min)
    return closest or asked, known
