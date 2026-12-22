"""One call from greeting to hang-up, with its trace.

This module does not know which channel the call came from (INV-8): it receives a Pipecat
transport already built by `call_transports/`, the `CallSession` and that transport's audio format.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from functools import partial
from typing import Protocol
from zoneinfo import ZoneInfo

from pipecat.flows import FlowManager
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import LLMService
from pipecat.transports.base_transport import BaseTransport
from pipecat.workers.runner import WorkerRunner

from voice_call_agent.booking_flow.farewell import ANSWER_WAIT_SECS
from voice_call_agent.call_session.session import CallSession
from voice_call_agent.conversation_content.content_loader import (
    DEFAULT_LOCALE,
    ConversationContent,
)
from voice_call_agent.observability.call_logging import bind_call_logger, log_call_started
from voice_call_agent.observability.call_trace import ServiceVersions
from voice_call_agent.observability.call_trace_recorder import CallTraceRecorder
from voice_call_agent.observability.call_trace_store import CallTraceSink, publish_trace
from voice_call_agent.observability.conversation_transcript import (
    ConversationTranscriptSink,
    keep_transcript,
)
from voice_call_agent.observability.cost_estimation import PriceTable
from voice_call_agent.observability.error_reporting import errors_recorded_by, report_error
from voice_call_agent.observability.error_taxonomy import ERROR_CATALOG, ErrorCode
from voice_call_agent.observability.upstream_attribution import upstreams_recorded_by
from voice_call_agent.scheduling_backend.scheduling_errors import (
    SchedulingBackendError,
    SchedulingBackendUnavailableError,
)
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome
from voice_call_agent.scheduling_backend.scheduling_port import SchedulingBackend
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.call_ending import (
    SILENCE_LIMIT_SECS,
    report_silence_limit,
    say_goodbye_when_unanswered,
    start_on_connect_and_stop_on_hang_up,
)
from voice_call_agent.speech_pipeline.call_plan import CallPlan, plan_call
from voice_call_agent.speech_pipeline.language_lock import (
    LanguageLock,
    ModelInstructions,
    language_switch,
)
from voice_call_agent.speech_pipeline.pipeline_assembly import (
    AssembledPipeline,
    SpeechServiceFactories,
    assemble_speech_pipeline,
)


class ConversationRunner(Protocol):
    """What a call transport invokes to hold a conversation."""

    async def run(
        self,
        transport: BaseTransport,
        session: CallSession,
        audio_format: AudioFormat,
        *,
        startup_error: ErrorCode | None = None,
    ) -> None: ...


class PipecatConversationRunner:
    """Holds the conversation over a Pipecat pipeline and publishes the call's trace."""

    def __init__(
        self,
        *,
        factories: SpeechServiceFactories,
        contents: Mapping[str, ConversationContent],
        default_locale: str = DEFAULT_LOCALE,
        services: ServiceVersions,
        prices: PriceTable,
        trace_sinks: Sequence[CallTraceSink],
        scheduling_backend: SchedulingBackend | None = None,
        transcript_sink: ConversationTranscriptSink | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        silence_limit_secs: float = SILENCE_LIMIT_SECS,
        answer_wait_secs: float = ANSWER_WAIT_SECS,
    ) -> None:
        """`contents` holds each loaded locale's content: a call starts in `default_locale` and,
        with more than one, locks the caller's language on their first turn of two words or more.
        `transcript_sink` keeps what was said in each call: development only (ADR 0017)."""
        self._factories = factories
        self._contents = contents
        self._default_locale = default_locale
        self._services = services
        self._prices = prices
        self._trace_sinks = trace_sinks
        self._backend = scheduling_backend
        self._transcript_sink = transcript_sink
        self._clock = clock
        self.silence_limit_secs = silence_limit_secs
        self._answer_wait_secs = answer_wait_secs

    async def run(
        self,
        transport: BaseTransport,
        session: CallSession,
        audio_format: AudioFormat,
        *,
        startup_error: ErrorCode | None = None,
    ) -> None:
        """Run until the call ends (hang-up, goodbye, silence, cancel), then publish its trace."""
        context = session.trace_context()
        call_logger = bind_call_logger(context)
        log_call_started(call_logger, session.caller_phone, session.identity_verified)
        recorder = CallTraceRecorder(context, self._services, self._prices)
        if startup_error is not None:
            # The transport already reported it, before the call had a recorder.
            recorder.record_error(ERROR_CATALOG[startup_error])
        last_prompt = _LastSystemPrompt(
            plan_call(
                session,
                contents=self._contents,
                default_locale=self._default_locale,
                backend=self._backend,
                recorder=recorder,
                today_in=self._today_in,
                answer_wait_secs=self._answer_wait_secs,
            )
        )
        plan = last_prompt.plan
        conversation = LLMContext()
        # Errors and upstreams reported anywhere in this call's tasks land in its trace.
        with errors_recorded_by(recorder), upstreams_recorded_by(recorder):
            try:
                await self._converse(transport, audio_format, recorder, plan, conversation)
            finally:
                trace = recorder.finish()
                await self._close_backend_call(session, trace.outcome)
                await publish_trace(trace, self._trace_sinks)
                if self._transcript_sink is not None:
                    messages = conversation.get_messages()
                    await keep_transcript(self._transcript_sink, trace, last_prompt.text, messages)
                call_logger.bind(
                    duration_s=round(trace.duration_s, 1),
                    turns=len(trace.turns),
                    outcome=trace.outcome.value,
                    real_failure=trace.real_failure,
                    cost_usd=trace.cost.usd,
                ).info("call ended")

    async def _converse(
        self,
        transport: BaseTransport,
        audio_format: AudioFormat,
        recorder: CallTraceRecorder,
        plan: CallPlan,
        conversation: LLMContext,
    ) -> None:
        lock = _language_lock(plan, self._factories, tuple(self._contents), recorder)
        assembled = await assemble_speech_pipeline(
            transport, self._factories, plan.system_prompt, conversation, language_lock=lock
        )
        worker = PipelineWorker(
            assembled.pipeline,
            params=PipelineParams(
                audio_in_sample_rate=audio_format.input_sample_rate_hz,
                audio_out_sample_rate=audio_format.output_sample_rate_hz,
                enable_metrics=True,
                enable_usage_metrics=True,
            ),
            observers=[*recorder.observers, *plan.observers],
            idle_timeout_secs=self.silence_limit_secs,
        )
        # Signals belong to the HTTP server, which drains calls before stopping.
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        start = _conversation_start(plan, assembled, worker, transport, recorder)
        report_silence_limit(worker)
        start_on_connect_and_stop_on_hang_up(transport, runner, start)
        await runner.add_workers(worker)
        await runner.run()

    def _today_in(self, timezone: str) -> date:
        return self._clock().astimezone(ZoneInfo(timezone)).date()

    async def _close_backend_call(self, session: CallSession, outcome: CallOutcome) -> None:
        """Close the backend's record of a call it resolved (manifest §4.2, step 7)."""
        if self._backend is None or session.business_id is None:
            return
        try:
            await self._backend.close_call(session.call_id, outcome)
        except SchedulingBackendError as error:
            report_error(
                ErrorCode.SCHEDULING_BACKEND_UNAVAILABLE
                if isinstance(error, SchedulingBackendUnavailableError)
                else ErrorCode.SCHEDULING_BACKEND_REJECTED,
                error=error,
            )


class _LastSystemPrompt:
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


def _language_lock(
    plan: CallPlan,
    factories: SpeechServiceFactories,
    locales: Sequence[str],
    recorder: CallTraceRecorder,
) -> LanguageLock | None:
    """The lock of a call that can move to the caller's language; `None` for one that cannot
    (one locale loaded, or speech services without settings per locale)."""
    tts_for, stt_for = factories.tts_settings_for, factories.stt_settings_for
    if plan.instructions_in is None or tts_for is None or stt_for is None:
        return None
    switch = language_switch(
        instructions_in=plan.instructions_in,
        tts_settings_for=tts_for,
        stt_settings_for=stt_for,
        on_locked=recorder.record_locked_locale,
    )
    return LanguageLock(locale=plan.locale, supported=locales, switch=switch)


class FlowNeedsALanguageModelError(TypeError):
    """The language model factory built a service that cannot call functions."""


def _conversation_start(
    plan: CallPlan,
    assembled: AssembledPipeline,
    worker: PipelineWorker,
    transport: BaseTransport,
    recorder: CallTraceRecorder,
) -> Callable[[], Awaitable[None]]:
    """What happens when the caller connects: the booking flow's first node, which says the
    business's greeting, or the generic greeting of a call that books nothing."""
    if plan.booking_flow is None:
        greeting = plan.greeting

        async def greet() -> None:
            await worker.queue_frames([TTSSpeakFrame(greeting)])

        return greet
    if not isinstance(assembled.language_model, LLMService):
        raise FlowNeedsALanguageModelError(type(assembled.language_model).__name__)
    flows = FlowManager(
        worker=worker,
        llm=assembled.language_model,
        context_aggregator=assembled.context_aggregator,
        transport=transport,
    )
    graph = plan.booking_flow
    unanswered = partial(graph.unanswered, flows)
    say_goodbye_when_unanswered(assembled.context_aggregator.user(), unanswered)
    initial_node = graph.initial_node()

    async def model_replied(said_something: bool) -> None:
        await graph.model_replied(flows, said_something=said_something)

    # A response that said nothing is answered by the code, not left as silence.
    recorder.on_model_reply(model_replied)

    async def start_flow() -> None:
        await flows.initialize(initial_node)

    return start_flow
