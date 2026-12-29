"""An availability just read, kept for one call so it is not asked for again.

The caller waits on every request inside a turn, and the day checked is read again moments later
when the booking is proposed. Wraps one call's `SchedulingBackend`: what was read is at most
`MAX_AGE_SECONDS` old and is forgotten around any write; the backend still checks for a conflict
itself when it books.
"""

import time
from collections.abc import Awaitable, Callable
from datetime import date

from voice_call_agent.scheduling_backend.scheduling_models import (
    Appointment,
    AvailabilityResult,
    BookingRequest,
    CallerMessage,
    CallOutcome,
    CancellationRequest,
    RescheduleRequest,
    WriteResult,
)
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend

MAX_AGE_SECONDS = 30.0


class RecentAvailabilityBackend:
    """A `SchedulingBackend` that answers a repeated availability read from the last one."""

    def __init__(
        self,
        backend: SchedulingBackend,
        *,
        max_age_seconds: float = MAX_AGE_SECONDS,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backend = backend
        self._max_age_seconds = max_age_seconds
        self._now = now
        # By call, service and day: when its request started and what it answered.
        self._kept: dict[tuple[str, str, date], tuple[float, AvailabilityResult]] = {}
        self._writes = 0
        """Moves when a write starts and ends: a read that spans it is not kept."""

    async def availability(self, call_id: str, service_id: str, day: date) -> AvailabilityResult:
        key = (call_id, service_id, day)
        started = self._now()
        if (kept := self._kept.get(key)) and started - kept[0] < self._max_age_seconds:
            return kept[1].model_copy(deep=True)  # Its list of starts can be changed.
        writes = self._writes
        result = await self._backend.availability(call_id, service_id, day)
        if writes == self._writes:
            self._kept[key] = (started, result.model_copy(deep=True))
        return result

    async def upcoming_appointments(self, call_id: str) -> list[Appointment]:
        return await self._backend.upcoming_appointments(call_id)

    async def book_appointment(self, request: BookingRequest) -> WriteResult:
        return await self._forgetting(lambda: self._backend.book_appointment(request))

    async def reschedule_appointment(self, request: RescheduleRequest) -> WriteResult:
        return await self._forgetting(lambda: self._backend.reschedule_appointment(request))

    async def cancel_appointment(self, request: CancellationRequest) -> WriteResult:
        return await self._forgetting(lambda: self._backend.cancel_appointment(request))

    async def leave_message(self, message: CallerMessage) -> None:
        await self._backend.leave_message(message)

    async def close_call(self, call_id: str, outcome: CallOutcome) -> None:
        await self._backend.close_call(call_id, outcome)

    async def _forgetting(self, write: Callable[[], Awaitable[WriteResult]]) -> WriteResult:
        """The write, with everything read forgotten whether it is done, rejected or fails."""
        self._forget()
        try:
            return await write()
        finally:
            self._forget()

    def _forget(self) -> None:
        self._writes += 1
        self._kept.clear()
