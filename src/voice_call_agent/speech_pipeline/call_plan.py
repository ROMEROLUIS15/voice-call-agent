"""What a call says and can do: its prompt, its greeting and, with a business, its booking flow.

A call whose business the backend resolved gets the booking prompt with that business's catalog
and the booking conversation as a Pipecat Flows graph, which says the business's greeting; any
other call gets the prompt that books nothing and the generic greeting (ADR 0019). A call starts
in the default locale; with more than one locale loaded, the plan also says what the model is
told in the caller's language once `speech_pipeline.language_lock` locks it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time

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
from voice_call_agent.scheduling_backend.recent_availability import RecentAvailabilityBackend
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
    not_heard: Callable[[], str]
    """What to ask a caller whose turn brought no words, in the call's language at that moment."""
    booking_flow: BookingGraph | None
    observers: tuple[BaseObserver, ...] = ()
    """What the call's pipeline reports to the booking flow: whether a read-back was heard."""
    locale: str = DEFAULT_LOCALE
    """The locale the call starts in, until the caller's first turn of two words or more locks
    theirs."""
    instructions_in: Callable[[str], ModelInstructions] | None = None
    """Moves the call's content to another locale and says what the model is told in it;
    `None` when only one locale is loaded and the call cannot switch."""
    unsupported_language: Callable[[], str] = lambda: ""
    """What a call without a booking flow says to a caller who asks for a language the agent
    does not speak, in the call's language at that moment."""
    after_booking: Callable[[], bool] = lambda: False
    """Whether the call is on a step where a silent caller gets the goodbye instead."""


class LastSystemPrompt:
    """The system prompt a call ends with, for its transcript: the plan's, or the one in the
    caller's language once the call switched to it."""

    def __init__(self, plan: CallPlan) -> None:
        self.text = plan.system_prompt
        self.plan = plan
        """The call's plan, whose switch to another locale keeps the prompt it moves to."""
        if plan.instructions_in is not None:
            self.plan = replace(plan, instructions_in=self._kept(plan.instructions_in))

    def _kept(
        self, instructions_in: Callable[[str], ModelInstructions]
    ) -> Callable[[str], ModelInstructions]:
        def moved(locale: str) -> ModelInstructions:
            told = instructions_in(locale)
            self.text = told.system_instruction
            return told

        return moved


def plan_call(
    session: CallSession,
    *,
    contents: Mapping[str, ConversationContent],
    default_locale: str,
    backend: SchedulingBackend | None,
    recorder: CallTraceRecorder,
    now_in: Callable[[str], datetime],
    answer_wait_secs: float = ANSWER_WAIT_SECS,
) -> CallPlan:
    """`contents` holds every loaded locale's content; the call starts in `default_locale`. `now_in`
    gives the time in a zone: the business's, for "mañana" and a day of another year."""
    business = session.business_context
    if backend is None or business is None or session.business_id is None:
        return _plan_without_booking(contents, default_locale)

    content = contents[default_locale]
    started = now_in(business.timezone)

    def today() -> date:  # Asked when used: a call can cross midnight.
        return now_in(business.timezone).date()

    role = booking_prompt(content, business, started.date(), started.time())
    hearing = LineHearing()  # A "sí" said over the read-back books nothing.
    # A goodbye spoken over, even by a voice that brought no turn, does not end the call.
    goodbye = GoodbyeHearing(words=lambda: recorder.caller_words, call_id=session.call_id)
    farewell = _farewell(content, business, session.call_id, goodbye, answer_wait_secs)
    graph = _booking_graph(
        session,
        business,
        content=content,
        role=role,
        backend=backend,
        recorder=recorder,
        today=today,
        hearing=hearing,
        farewell=farewell,
        day_languages=tuple(contents.values()),
    )
    switch_to = _booking_in(graph, business, contents, now_in, started.time(), hearing)
    return CallPlan(
        system_prompt=role,
        greeting=business.greeting,
        not_heard=lambda: farewell.content.not_heard,  # The graph moves it with the call.
        booking_flow=graph,
        observers=(hearing, goodbye),
        locale=default_locale,
        instructions_in=switch_to if len(contents) > 1 else None,
        after_booking=lambda: farewell.after_booking,
    )


def _booking_in(
    graph: BookingGraph,
    business: BusinessContext,
    contents: Mapping[str, ConversationContent],
    now_in: Callable[[str], datetime],
    started_at: time,
    hearing: LineHearing,
) -> Callable[[str], ModelInstructions]:
    """Moves a booking call's content to another locale and says what the model is told in it. A
    proposal read back before is read back again in the new one before a yes books it."""

    def booking_in(locale: str) -> ModelInstructions:
        today = now_in(business.timezone).date()
        localized_role = booking_prompt(contents[locale], business, today, started_at)
        earlier = graph.given_tasks()  # Replaced in the conversation by the localized task.
        graph.use_content(contents[locale], localized_role)
        hearing.language_changed()
        return ModelInstructions(localized_role, graph.current_task(), replaces=earlier)

    return booking_in


def _plan_without_booking(
    contents: Mapping[str, ConversationContent], default_locale: str
) -> CallPlan:
    """The prompt that books nothing and the generic greeting; in another locale, its prompt."""
    content = contents[default_locale]

    def prompt_in(locale: str) -> ModelInstructions:
        nonlocal content
        content = contents[locale]
        return ModelInstructions(content.system_prompt, task=None)

    return CallPlan(
        system_prompt=content.system_prompt,
        greeting=content.greeting,
        not_heard=lambda: content.not_heard,
        unsupported_language=lambda: content.language_unsupported,
        booking_flow=None,
        locale=default_locale,
        instructions_in=prompt_in if len(contents) > 1 else None,
    )


def _farewell(
    content: ConversationContent,
    business: BusinessContext,
    call_id: str,
    goodbye: GoodbyeHearing,
    answer_wait_secs: float,
) -> Farewell:
    return Farewell(
        content=content,
        business_name=business.name,
        call_id=call_id,
        watch=goodbye.arm,
        voice_unanswered=goodbye.voice_unanswered,
        answer_wait_secs=answer_wait_secs,
    )


def _booking_graph(
    session: CallSession,
    business: BusinessContext,
    *,
    content: ConversationContent,
    role: str,
    backend: SchedulingBackend,
    recorder: CallTraceRecorder,
    today: Callable[[], date],
    hearing: LineHearing,
    farewell: Farewell,
    day_languages: tuple[ConversationContent, ...],
) -> BookingGraph:
    """The booking conversation of a call whose business was resolved, in `content`'s locale."""
    # Each request the conversation makes lands in the call's trace with how long it took.
    timed = TimedSchedulingBackend(backend, recorder.record_backend_request)
    # An availability just read is not asked for again: the trace lists only real requests.
    recent = RecentAvailabilityBackend(timed)
    guard = BookingGuard(
        call_id=session.call_id,
        catalog=business.services,
        backend=recent,
        caller_turns=lambda: recorder.caller_turns,
        on_decision=recorder.record_write,
        read_back_missed=hearing.missed,
    )
    steps = BookingSteps(
        call_id=session.call_id,
        catalog=business.services,
        backend=recent,
        guard=guard,
        content=content,
        weekly_hours=business.weekly_hours,
        today=today,
        caller_words=lambda: recorder.caller_words,
        day_languages=day_languages,
        turns=lambda: recorder.caller_transcripts,
    )
    return BookingGraph(
        steps=steps,
        content=content,
        role=role,
        greeting=business.greeting,
        farewell=farewell,
        on_read_back=hearing.arm,
    )
