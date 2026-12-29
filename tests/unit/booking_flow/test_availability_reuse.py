"""The booking steps and the write guard of a call share an availability just read."""

from datetime import date, time, timedelta

from tests.practice_catalogs import TWO_BUSINESSES
from tests.write_guard_fixtures import CALL_ID, EVERY_DAY_WORD, TUESDAY, guarded_call
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.scheduling_backend.recent_availability import RecentAvailabilityBackend
from voice_call_agent.scheduling_backend.scheduling_models import (
    AvailabilityResult,
    BookingRequest,
    WriteRejected,
    WriteRejectionReason,
    WriteResult,
)


class CountingSchedule:
    """The practice schedule, counting the availability it is asked for; a booking conflicts."""

    def __init__(self, schedule: InMemorySchedule) -> None:
        self._schedule = schedule
        self.reads = 0

    async def availability(self, call_id: str, service_id: str, day: date) -> AvailabilityResult:
        self.reads += 1
        return await self._schedule.availability(call_id, service_id, day)

    async def book_appointment(self, request: BookingRequest) -> WriteResult:
        return WriteRejected(reason=WriteRejectionReason.SLOT_CONFLICT)


async def test_the_steps_and_the_guard_share_a_read_until_a_write_is_rejected() -> None:
    counted: list[CountingSchedule] = []
    shared: list[RecentAvailabilityBackend] = []

    def wrap(schedule: InMemorySchedule) -> RecentAvailabilityBackend:
        counted.append(CountingSchedule(schedule))
        # Only reads and books here.
        shared.append(RecentAvailabilityBackend(counted[0]))  # type: ignore[arg-type]
        return shared[0]

    call = await guarded_call(wrap=wrap)
    business = TWO_BUSINESSES.business("barbershop")
    steps = BookingSteps(
        call_id=CALL_ID,
        catalog=business.services,
        backend=shared[0],
        guard=call.guard,
        content=load_conversation_content(),
        weekly_hours=business.weekly_hours,
        today=lambda: TUESDAY - timedelta(days=1),
        caller_words=lambda: EVERY_DAY_WORD,
    )
    outcome = await steps.check_availability(
        {
            "service_id": "haircut",
            "day_number": TUESDAY.day,
            "start": "11:00",
            "client_name": "Ana Ejemplo",
        }
    )
    assert outcome.next_step is Step.CONFIRM
    assert counted[0].reads == 1
    assert steps.proposal is not None
    call.caller_speaks()
    await call.guard.confirm(steps.proposal.proposal_id)
    await call.guard.propose("haircut", TUESDAY, time(11), "Ana Ejemplo")
    assert counted[0].reads == 2
