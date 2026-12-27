"""A call's plan says what the model is told in the caller's language once it is locked."""

from collections.abc import Mapping
from datetime import date, datetime, time

from tests.call_trace_factory import SERVICES
from tests.practice_catalogs import MONDAY, barbershop_phone_call, schedule
from voice_call_agent.call_session.business_resolution import BusinessResolved
from voice_call_agent.call_session.session import CallSession
from voice_call_agent.call_session.session_builders import build_twilio_session
from voice_call_agent.conversation_content.business_briefing import booking_prompt
from voice_call_agent.conversation_content.content_loader import (
    ConversationContent,
    load_conversation_content,
)
from voice_call_agent.observability.call_trace_recorder import CallTraceRecorder
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.speech_pipeline.call_plan import CallPlan, plan_call
from voice_call_agent.speech_pipeline.language_lock import ModelInstructions

SPANISH, ENGLISH = load_conversation_content("es"), load_conversation_content("en")
BOTH = {"es": SPANISH, "en": ENGLISH}


def _plan(
    session: CallSession,
    backend: InMemorySchedule | None,
    contents: Mapping[str, ConversationContent],
) -> CallPlan:
    recorder = CallTraceRecorder(session.trace_context(), SERVICES, load_price_table())
    return plan_call(
        session,
        contents=contents,
        default_locale="es",
        backend=backend,
        recorder=recorder,
        now_in=lambda _timezone: datetime.combine(MONDAY, time(10, 10)),
    )


async def _booking_call() -> tuple[CallSession, InMemorySchedule]:
    practice = schedule()
    session = barbershop_phone_call("CA-plan")
    resolution = await practice.resolve_call_business(session)
    assert isinstance(resolution, BusinessResolved)
    return session.resolve_business(resolution.business_id, resolution.context), practice


async def test_a_booking_call_switches_to_the_english_role_and_replaces_the_request_task() -> None:
    session, practice = await _booking_call()
    plan = _plan(session, practice, BOTH)
    assert plan.locale == "es"
    assert plan.instructions_in is not None and plan.booking_flow is not None
    plan.booking_flow.initial_node()  # The call waits at the request for the caller's turn.
    business = session.business_context
    assert business is not None
    assert plan.not_heard() == SPANISH.not_heard
    told = plan.instructions_in("en")
    assert plan.not_heard() == ENGLISH.not_heard
    assert not plan.after_booking()
    assert told == ModelInstructions(
        system_instruction=booking_prompt(ENGLISH, business, date(2026, 10, 26), time(10, 10)),
        task=ENGLISH.booking_flow.tasks.request,
        # The Spanish task the model was given takes the English one in its place.
        replaces=frozenset({SPANISH.booking_flow.tasks.request}),
    )
    assert plan.system_prompt == booking_prompt(
        SPANISH, business, MONDAY, time(10, 10)
    )  # Starts in Spanish.


async def test_a_call_without_a_business_switches_to_the_english_system_prompt() -> None:
    session = build_twilio_session("CA-plain", "+584120000000", "+13055550100")
    plan = _plan(session, None, BOTH)
    assert plan.system_prompt == SPANISH.system_prompt
    assert plan.greeting == SPANISH.greeting
    assert plan.instructions_in is not None
    assert plan.instructions_in("en") == ModelInstructions(ENGLISH.system_prompt, task=None)
    assert plan.not_heard() == ENGLISH.not_heard


async def test_a_call_with_one_locale_cannot_switch() -> None:
    session, practice = await _booking_call()
    assert _plan(session, practice, {"es": SPANISH}).instructions_in is None
