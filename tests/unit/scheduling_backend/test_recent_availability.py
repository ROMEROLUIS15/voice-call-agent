"""An availability just read is not asked for again, and never survives a write."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, time, timedelta
from uuid import uuid4

import pytest

from voice_call_agent.scheduling_backend.recent_availability import RecentAvailabilityBackend
from voice_call_agent.scheduling_backend.scheduling_errors import (
    SchedulingBackendUnavailableError,
)
from voice_call_agent.scheduling_backend.scheduling_models import (
    Appointment,
    AvailabilityResult,
    AvailableSlots,
    BookingRequest,
    CallerMessage,
    CallOutcome,
    CancellationRequest,
    RescheduleRequest,
    WriteRejected,
    WriteRejectionReason,
    WriteResult,
    WriteSucceeded,
)

DAY = date(2030, 1, 7)


class CountingBackend:
    """Offers one start and counts the reads; reads and writes can be held or made to fail."""

    def __init__(self) -> None:
        self.reads = 0
        self.down = False
        self.rejects = False
        self.passed_on: list[str] = []
        self.read_gate: asyncio.Event | None = None
        self.write_gate: asyncio.Event | None = None

    async def availability(self, call_id: str, service_id: str, day: date) -> AvailabilityResult:
        self.reads += 1
        if self.read_gate is not None:
            await self.read_gate.wait()
        if self.down:
            raise SchedulingBackendUnavailableError("down")
        return AvailableSlots(day=day, slots=[time(9)])

    async def book_appointment(self, request: BookingRequest) -> WriteResult:
        return await self._write()

    async def reschedule_appointment(self, request: RescheduleRequest) -> WriteResult:
        return await self._write()

    async def cancel_appointment(self, request: CancellationRequest) -> WriteResult:
        return await self._write()

    async def upcoming_appointments(self, call_id: str) -> list[Appointment]:
        self.passed_on.append("upcoming_appointments")
        return []

    async def leave_message(self, message: CallerMessage) -> None:
        self.passed_on.append("leave_message")

    async def close_call(self, call_id: str, outcome: CallOutcome) -> None:
        self.passed_on.append("close_call")

    async def _write(self) -> WriteResult:
        if self.write_gate is not None:
            await self.write_gate.wait()
        if self.down:
            raise SchedulingBackendUnavailableError("down")
        if self.rejects:
            return WriteRejected(reason=WriteRejectionReason.SLOT_CONFLICT)
        return WriteSucceeded(appointment_id="appointment-1")


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _cached(backend: CountingBackend, clock: Clock | None = None) -> RecentAvailabilityBackend:
    return RecentAvailabilityBackend(backend, now=clock or Clock())


async def _book(cached: RecentAvailabilityBackend) -> None:
    await cached.book_appointment(
        BookingRequest(
            call_id="call-1",
            service_id="cut",
            day=DAY,
            start=time(9),
            client_name="Ana Ejemplo",
            idempotency_key=uuid4(),
        )
    )


async def _reschedule(cached: RecentAvailabilityBackend) -> None:
    await cached.reschedule_appointment(
        RescheduleRequest(
            call_id="call-1",
            appointment_id="appointment-1",
            new_day=DAY,
            new_start=time(9),
            identity=None,
            idempotency_key=uuid4(),
        )
    )


async def _cancel(cached: RecentAvailabilityBackend) -> None:
    await cached.cancel_appointment(
        CancellationRequest(
            call_id="call-1",
            appointment_id="appointment-1",
            identity=None,
            idempotency_key=uuid4(),
        )
    )


Write = Callable[[RecentAvailabilityBackend], Awaitable[None]]
WRITES: list[Write] = [_book, _reschedule, _cancel]


async def test_two_equal_reads_make_one_request() -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    first = await cached.availability("call-1", "cut", DAY)
    assert await cached.availability("call-1", "cut", DAY) == first
    assert backend.reads == 1


@pytest.mark.parametrize(
    ("call_id", "service_id", "day"),
    [
        ("call-2", "cut", DAY),
        ("call-1", "beard", DAY),
        ("call-1", "cut", DAY + timedelta(days=1)),
    ],
)
async def test_another_call_service_or_day_is_asked(
    call_id: str, service_id: str, day: date
) -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    await cached.availability("call-1", "cut", DAY)
    await cached.availability(call_id, service_id, day)
    assert backend.reads == 2


async def test_a_read_expires_thirty_seconds_after_its_request_started() -> None:
    backend, clock = CountingBackend(), Clock()
    cached = _cached(backend, clock)
    backend.read_gate = asyncio.Event()
    slow = asyncio.create_task(cached.availability("call-1", "cut", DAY))
    await asyncio.sleep(0)
    clock.now += 20  # The answer takes this long.
    backend.read_gate.set()
    await slow
    clock.now += 9.9
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 1
    clock.now += 0.1
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 2


async def test_an_error_is_not_kept() -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    backend.down = True
    with pytest.raises(SchedulingBackendUnavailableError):
        await cached.availability("call-1", "cut", DAY)
    backend.down = False
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 2


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("answer", ["succeeds", "rejects", "raises"])
async def test_a_write_forgets_what_was_read(write: Write, answer: str) -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    await cached.availability("call-1", "cut", DAY)
    backend.rejects, backend.down = answer == "rejects", answer == "raises"
    if answer == "raises":
        with pytest.raises(SchedulingBackendUnavailableError):
            await write(cached)
    else:
        await write(cached)
    backend.down = False
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 2


async def test_a_read_in_flight_when_a_write_starts_is_not_kept() -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    backend.read_gate = asyncio.Event()
    read = asyncio.create_task(cached.availability("call-1", "cut", DAY))
    await asyncio.sleep(0)
    await _book(cached)
    backend.read_gate.set()
    await read
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 2


async def test_a_read_started_during_a_write_is_not_kept_after_it() -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    backend.write_gate = asyncio.Event()
    write = asyncio.create_task(_book(cached))
    await asyncio.sleep(0)
    await cached.availability("call-1", "cut", DAY)
    backend.write_gate.set()
    await write
    await cached.availability("call-1", "cut", DAY)
    assert backend.reads == 2


async def test_changing_a_returned_result_does_not_change_what_is_kept() -> None:
    cached = _cached(CountingBackend())
    for _ in range(2):  # The one asked for and the one kept.
        returned = await cached.availability("call-1", "cut", DAY)
        assert isinstance(returned, AvailableSlots)
        assert returned.slots == [time(9)]
        returned.slots.append(time(10))


async def test_the_other_requests_pass_through() -> None:
    backend = CountingBackend()
    cached = _cached(backend)
    assert await cached.upcoming_appointments("call-1") == []
    await cached.leave_message(
        CallerMessage(
            call_id="call-1", caller_name="Ana Ejemplo", reason="Consulta", callback_phone=None
        )
    )
    await cached.close_call("call-1", CallOutcome.INFO_ONLY)
    assert backend.passed_on == ["upcoming_appointments", "leave_message", "close_call"]
