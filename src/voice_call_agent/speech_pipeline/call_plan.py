"""What a call says and can do: its prompt, its greeting and, with a business, its booking flow.

A call whose business the backend resolved gets the booking prompt with that business's catalog
and the booking conversation as a Pipecat Flows graph, which says the business's greeting; any
other call gets the prompt that books nothing and the generic greeting (ADR 0019). A call starts
in the default locale; with more than one locale loaded, the plan also says what the model is
told in the caller's language once `speech_pipeline.language_lock` locks it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date

from pipecat.observers.base_observer import BaseObserver

from voice_call_agent.booking_flow.booking_graph import BookingGraph
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.farewell import ANSWER_WAIT_SECS, Farewell
from voice_call_agent.call_session.session import CallSession
from voice_call_agent.conversation_content.business_briefing import booking_prompt
from voice_call_agent.conversation_content.content_loader import (
    DEFAULT_LOCALE,
    ConversationContent,
)
from voice_call_agent.observability.backend_timing import TimedSchedulingBackend
from voice_call_agent.observability.call_trace_recorder import CallTraceRecorder
from voice_call_agent.scheduling_backend.scheduling_models import BusinessContext
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend
from voice_call_agent.speech_pipeline.goodbye_hearing import GoodbyeHearing
from voice_call_agent.speech_pipeline.language_lock import ModelInstructions
from voice_call_agent.speech_pipeline.line_hearing import LineHearing
from voice_call_agent.write_guards.booking_guard import BookingGuard


@dataclass(frozen=True)
class CallPlan:
    system_prompt: str
    greeting: str
    """Said when the call connects; a booking flow says it in its first node instead."""
    booking_flow: BookingGraph | None
    observers: tuple[BaseObserver, ...] = ()
    """What the call's pipeline reports to the booking flow: whether a read-back was heard."""
    locale: str = DEFAULT_LOCALE
    """The locale the call starts in, until the caller's first turn of two words or more locks
    theirs."""
    instructions_in: Callable[[str], ModelInstructions] | None = None
    """Moves the call's content to another locale and says what the model is told in it;
    `None` when only one locale is loaded and the call cannot switch."""


def plan_call(
    session: CallSession,
    *,
    contents: Mapping[str, ConversationContent],
    default_locale: str,
    backend: SchedulingBackend | None,
    recorder: CallTraceRecorder,
    today_in: Callable[[str], date],
    answer_wait_secs: float = ANSWER_WAIT_SECS,
) -> CallPlan:
    """`contents` holds every loaded locale's content; the call starts in `default_locale`.
    `today_in` gives today's date in a time zone: the business's, for "mañana" to be right."""
    content = contents[default_locale]
    can_switch = len(contents) > 1
    business = session.business_context
    if backend is None or business is None or session.business_id is None:
        return _plan_without_booking(contents, default_locale)
    today = today_in(business.timezone)
    role = booking_prompt(content, business, today)
    hearing = LineHearing()  # A "sí" said over the read-back books nothing.
    # A goodbye spoken over, even by a voice that brought no turn, does not end the call.
    goodbye = GoodbyeHearing(words=lambda: recorder.caller_words, call_id=session.call_id)
    graph = _booking_graph(
        session,
        business,
        content=content,
        role=role,
        backend=backend,
        recorder=recorder,
        today=today,
        hearing=hearing,
        goodbye=goodbye,
        answer_wait_secs=answer_wait_secs,
    )

    def booking_in(locale: str) -> ModelInstructions:
        localized = contents[locale]
        localized_role = booking_prompt(localized, business, today)
        earlier = graph.given_tasks()  # Replaced in the conversation by the localized task.
        graph.use_content(localized, localized_role)
        return ModelInstructions(localized_role, graph.current_task(), replaces=earlier)

    return CallPlan(
        system_prompt=role,
        greeting=business.greeting,
        booking_flow=graph,
        observers=(hearing, goodbye),
        locale=default_locale,
        instructions_in=booking_in if can_switch else None,
    )


def _plan_without_booking(
    contents: Mapping[str, ConversationContent], default_locale: str
) -> CallPlan:
    """The prompt that books nothing and the generic greeting; in another locale, its prompt."""
    content = contents[default_locale]

    def prompt_in(locale: str) -> ModelInstructions:
        return ModelInstructions(contents[locale].system_prompt, task=None)

    return CallPlan(
        system_prompt=content.system_prompt,
        greeting=content.greeting,
        booking_flow=None,
        locale=default_locale,
        instructions_in=prompt_in if len(contents) > 1 else None,
    )


def _booking_graph(
    session: CallSession,
    business: BusinessContext,
    *,
    content: ConversationContent,
    role: str,
    backend: SchedulingBackend,
    recorder: CallTraceRecorder,
    today: date,
    hearing: LineHearing,
    goodbye: GoodbyeHearing,
    answer_wait_secs: float,
) -> BookingGraph:
    """The booking conversation of a call whose business was resolved, in `content`'s locale."""
    # Each request the conversation makes lands in the call's trace with how long it took.
    timed = TimedSchedulingBackend(backend, recorder.record_backend_request)
    guard = BookingGuard(
        call_id=session.call_id,
        catalog=business.services,
        backend=timed,
        caller_turns=lambda: recorder.caller_turns,
        on_decision=recorder.record_write,
        read_back_missed=hearing.missed,
    )
    steps = BookingSteps(
        call_id=session.call_id,
        catalog=business.services,
        backend=timed,
        guard=guard,
        content=content,
        weekly_hours=business.weekly_hours,
        today=today,
        caller_words=lambda: recorder.caller_words,
    )
    return BookingGraph(
        steps=steps,
        content=content,
        role=role,
        greeting=business.greeting,
        farewell=Farewell(
            content=content,
            business_name=business.name,
            call_id=session.call_id,
            watch=goodbye.arm,
            voice_unanswered=goodbye.voice_unanswered,
            answer_wait_secs=answer_wait_secs,
        ),
        on_read_back=hearing.arm,
    )
