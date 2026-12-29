"""One call from greeting to hang-up, with its trace.

This module does not know which channel the call came from (INV-8): it receives a Pipecat
transport already built by `call_transports/`, the `CallSession` and that transport's audio format.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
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
    ended_after,
    report_silence_limit,
    start_on_connect_and_stop_on_hang_up,
)
from voice_call_agent.speech_pipeline.call_plan import CallPlan, LastSystemPrompt, plan_call
from voice_call_agent.speech_pipeline.conversation_start import conversation_start, lock_for
from voice_call_agent.speech_pipeline.pipeline_assembly import (
    SpeechServiceFactories,
    assemble_speech_pipeline,
)
from voice_call_agent.speech_pipeline.turn_hold import UNFINISHED_HOLD_SECS, TurnHold
from voice_call_agent.speech_pipeline.unfinished_phrase import unfinished_phrases
from voice_call_agent.speech_pipeline.unheard_caller import CallerWaits, UnheardCaller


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
        caller_waits: CallerWaits | None = None,
        unfinished_hold_secs: float = UNFINISHED_HOLD_SECS,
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
        self._caller_waits = caller_waits or CallerWaits()
        # Every loaded language's endings at once: callers mix them.
        self._turn_hold = TurnHold(unfinished_phrases(contents.values()), unfinished_hold_secs)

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
        last_prompt = LastSystemPrompt(
            plan_call(
                session,
                contents=self._contents,
                default_locale=self._default_locale,
                backend=self._backend,
                recorder=recorder,
                now_in=self._now_in,
                answer_wait_secs=self._answer_wait_secs,
            )
        )
        plan = last_prompt.plan
        conversation = LLMContext()
        # Errors and upstreams reported anywhere in this call's tasks land in its trace.
        with errors_recorded_by(recorder), upstreams_recorded_by(recorder):
            try:
                await self._converse(transport, audio_format, recorder, plan, conversation, session)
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
        session: CallSession,
    ) -> None:
        lock = lock_for(plan, self._factories, self._contents, recorder)
        assembled = await assemble_speech_pipeline(
            transport,
            self._factories,
            plan.system_prompt,
            conversation,
            language_lock=lock,
            user_idle_secs=self._caller_waits.silence_secs,
            turn_hold=self._turn_hold,
        )
        unheard = UnheardCaller(
            assembled.context_aggregator.user(),
            waits=self._caller_waits,
            line=plan.not_heard,
            after_booking=plan.after_booking,
        )
        worker = PipelineWorker(
            assembled.pipeline,
            params=PipelineParams(
                audio_in_sample_rate=audio_format.input_sample_rate_hz,
                audio_out_sample_rate=audio_format.output_sample_rate_hz,
                enable_metrics=True,
                enable_usage_metrics=True,
            ),
            observers=[*recorder.observers, *plan.observers, unheard],
            idle_timeout_secs=self.silence_limit_secs,
        )
        # Signals belong to the HTTP server, which drains calls before stopping.
        runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        start = conversation_start(plan, assembled, worker, transport, recorder, conversation, lock)
        report_silence_limit(worker)
        start_on_connect_and_stop_on_hang_up(transport, runner, start)
        await runner.add_workers(worker)
        async with ended_after(runner, session.max_duration_secs):
            await runner.run()

    def _now_in(self, timezone: str) -> datetime:
        return self._clock().astimezone(ZoneInfo(timezone))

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
