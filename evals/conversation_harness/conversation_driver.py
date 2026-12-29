"""Holds the conversation of one golden case through the real `PipecatConversationRunner`.

Only the providers, the network and the scheduling backend are replaced: the pipeline, turn
handling, interruptions, the language lock, the agent's tools, the write guards, the call trace
and its observers are the production ones. The call starts in the default locale and the case's
language reaches the lock as the one the speech-to-text detected (ADR 0021). The caller waits for
the agent to finish each reply before speaking, unless the turn barges in.
"""

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial

import openai
from pipecat.frames.frames import ErrorFrame
from pipecat.services.ai_service import AIService
from pipecat.transcriptions.language import Language

from evals.conversation_harness.call_transcript import SpokenTurn, call_transcript
from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.recording_sinks import RecordingTraceSink, TranscriptKeepingSink
from evals.conversation_harness.schedule_conditions import harness_clock, schedule_for
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from evals.golden_cases import GoldenCase
from voice_call_agent.call_session.business_resolution import BusinessResolved
from voice_call_agent.call_session.session import CallChannel, CallSession
from voice_call_agent.call_session.session_builders import (
    build_browser_session,
    build_client_link_session,
    build_twilio_session,
    build_whatsapp_session,
)
from voice_call_agent.call_transports.pipecat_webrtc_transport import (
    WEBRTC_AUDIO_FORMAT,
)
from voice_call_agent.call_transports.twilio_media_streams.pipecat_websocket_transport import (
    TWILIO_AUDIO_FORMAT,
)
from voice_call_agent.conversation_content.content_loader import (
    DEFAULT_LOCALE,
    ConversationContent,
)
from voice_call_agent.observability.call_trace import CallTrace, ServiceVersions
from voice_call_agent.observability.conversation_transcript import ConversationTranscriptSink
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.observability.error_taxonomy import ErrorCode
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.scheduling_backend.scheduling_models import BusinessContext
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner

# Fictitious numbers: the golden dataset never holds real personal data.
CALLER_PHONE = "+584120000000"
BUSINESS_PHONE = "+13055550100"

_START_TIMEOUT_S = 15.0
_REPLY_TIMEOUT_S = 30.0
"""A real model may take a while; a stalled conversation still fails instead of hanging."""
_END_TIMEOUT_S = 10.0
_AGENT_ENDS_WITHIN_S = 2.0
"""How long after its last reply the agent has to end a call its case is checked on."""
_SILENT_REPLY_S = 1.0
"""A reply whose audio all played before the model finished is over after this much silence."""
_SETTLED_S = 0.3
"""The agent is silent this long before the caller speaks: one reply's lines play back to back."""
_POLL_S = 0.01


class ConversationStalledError(Exception):
    """The agent did not do what the conversation was waiting for in time."""


class LanguageModelUnavailableError(Exception):
    """The model's provider failed during the call (a rate limit, an outage): the conversation
    measured the provider, not the agent."""


class LanguageModelConnectionLostError(LanguageModelUnavailableError):
    """The connection to the model's provider dropped during the call (a stream cut by the
    network, a request that timed out): the one failure worth holding the conversation again."""


@dataclass(frozen=True)
class ConversationRecord:
    """What happened in a golden case's conversation."""

    trace: CallTrace
    agent_lines: list[str]
    """What the agent was asked to say: the greeting, then one item per model response or line
    the code says (a proposal's read-back)."""
    code_lines: list[str]
    """The lines the code said after the greeting, not the model."""
    turns: tuple[SpokenTurn, ...]
    """The call in order: the agent's lines, with the tools called before each, and the
    caller's turns where the caller said them."""
    system_prompt: str
    """What the model was told when the call ended: the prompt of the business the call
    reached, or the one that books nothing, in the language the call was locked to."""
    synthesized_ms: float
    played_ms: float
    business: BusinessContext | None
    """The business the schedule resolved for the call; `None` without a schedule."""
    agent_ended_call: bool = False
    """The agent ended the call before the harness hung up."""

    @property
    def model_replies(self) -> list[str]:
        """What the model said: every line after the greeting that the code did not say."""
        said_by_code = set(self.code_lines)
        return [line for line in self.agent_lines[1:] if " ".join(line.split()) not in said_by_code]

    @property
    def agent_interrupted(self) -> bool:
        """Some of the agent's speech never reached the caller: it stopped when interrupted."""
        return self.played_ms < self.synthesized_ms


class _PromptKeepingModelFactory:
    """Creates the model under test, keeps the prompt it was given and notes whether its
    connection to the provider dropped (the call trace keeps only the error's code)."""

    def __init__(self, create: Callable[[str], AIService]) -> None:
        self._create = create
        self.system_prompt = ""
        self.connection_lost = False

    def create(self, system_prompt: str) -> AIService:
        self.system_prompt = system_prompt
        model = self._create(system_prompt)
        model.add_event_handler("on_error", self._note_error)
        return model

    async def _note_error(self, _: AIService, error: ErrorFrame) -> None:
        # `APITimeoutError` is one too: both mean the request never got its answer.
        if isinstance(error.exception, openai.APIConnectionError):
            self.connection_lost = True


async def hold_conversation(
    case: GoldenCase,
    *,
    contents: Mapping[str, ConversationContent],
    services: ServiceVersions,
    create_language_model: Callable[[str], AIService],
    transcript_sink: ConversationTranscriptSink | None = None,
) -> ConversationRecord:
    """Call, say each of the caller's turns, wait for the last reply and hang up. `contents`
    holds every locale the call may move to; it starts in the default one."""
    stt, tts = ScriptedSpeechToText(Language(case.language)), RecordingTextToSpeech()
    transport = LoopbackTransport()
    sink = RecordingTraceSink()
    schedule = schedule_for(case.schedule, case.business)
    model = _PromptKeepingModelFactory(create_language_model)
    kept = TranscriptKeepingSink(transcript_sink)
    runner = PipecatConversationRunner(
        factories=scripted_factories(stt, tts, model.create),
        contents=contents,
        default_locale=DEFAULT_LOCALE,
        services=services,
        prices=load_price_table(),
        trace_sinks=[sink],
        scheduling_backend=schedule,
        transcript_sink=kept,
        clock=harness_clock,
    )
    session, audio_format = _session_of(case)
    session = await _with_business(session, schedule)
    call = asyncio.create_task(runner.run(transport, session, audio_format))
    try:
        caller_turns = await _converse(case, stt, tts, transport)
        agent_ended_call = await _ended_by_the_agent(case, call)
    finally:
        await transport.hang_up()
        await asyncio.wait_for(call, _END_TIMEOUT_S)
        # Checked after a stall too: a provider failure is what stalls the call.
        _require_an_available_model(case, sink.traces, connection_lost=model.connection_lost)
    [trace] = sink.traces
    return ConversationRecord(
        trace=trace,
        agent_lines=tts.agent_lines,
        code_lines=tts.code_lines,
        turns=call_transcript(tts.agent_lines, tts.tool_calls, caller_turns),
        system_prompt=kept.transcript.system_prompt if kept.transcript else model.system_prompt,
        synthesized_ms=tts.synthesized_ms,
        played_ms=transport.output().played_ms,
        business=session.business_context,
        agent_ended_call=agent_ended_call,
    )


async def _ended_by_the_agent(case: GoldenCase, call: asyncio.Task[None]) -> bool:
    """Only a case that says whether the agent ends the call waits for it to end."""
    if case.expected.agent_ends_call is not None:
        await asyncio.wait({call}, timeout=_AGENT_ENDS_WITHIN_S)
    return call.done()


async def _with_business(session: CallSession, schedule: InMemorySchedule | None) -> CallSession:
    """Resolved as an entry does at the start of the call: the case's practice business."""
    if schedule is None:
        return session
    resolution = await schedule.resolve_call_business(session)
    if not isinstance(resolution, BusinessResolved):
        raise ConversationStalledError(f"the schedule did not resolve the call: {resolution}")
    return session.resolve_business(resolution.business_id, resolution.context)


def _session_of(case: GoldenCase) -> tuple[CallSession, AudioFormat]:
    call_id = f"golden-{case.id}"
    match case.channel:
        case CallChannel.WHATSAPP:
            session = build_whatsapp_session(call_id, CALLER_PHONE, BUSINESS_PHONE)
            return session, WEBRTC_AUDIO_FORMAT
        case CallChannel.TWILIO:
            return build_twilio_session(call_id, CALLER_PHONE, BUSINESS_PHONE), TWILIO_AUDIO_FORMAT
        case CallChannel.BROWSER:
            return build_browser_session(call_id), WEBRTC_AUDIO_FORMAT
        case CallChannel.CLIENT_LINK:
            session = build_client_link_session(call_id, CALLER_PHONE, BUSINESS_PHONE)
            return session, WEBRTC_AUDIO_FORMAT


def _require_an_available_model(
    case: GoldenCase, traces: list[CallTrace], *, connection_lost: bool
) -> None:
    failure = ErrorCode.LLM_EXCEPTION
    if failure in case.expected.real_failures:
        return
    if not any(error.code == failure for trace in traces for error in trace.errors):
        return
    if connection_lost:
        raise LanguageModelConnectionLostError(
            f"{case.id}: the language model's provider failed: its connection dropped"
        )
    raise LanguageModelUnavailableError(f"{case.id}: the language model's provider failed")


async def _converse(
    case: GoldenCase,
    stt: ScriptedSpeechToText,
    tts: RecordingTextToSpeech,
    transport: LoopbackTransport,
) -> list[tuple[int, str]]:
    """Each caller turn as `(agent lines spoken before it, what the caller said)`."""
    await transport.wait_until_ready(_START_TIMEOUT_S)
    await transport.connect()
    caller_turns = []
    for replies_so_far, turn in enumerate(case.turns):
        if turn.barge_in:
            await _wait_until(partial(_reply_started, transport, replies_so_far), "a reply")
        else:
            await _wait_until(partial(_reply_over, tts, transport, replies_so_far), "silence")
        caller_turns.append((len(tts.agent_lines), turn.says))
        await stt.caller_says(turn.says, Language(turn.language) if turn.language else None)
    await _wait_until(partial(_reply_over, tts, transport, len(case.turns)), "the last reply")
    return caller_turns


def _reply_started(transport: LoopbackTransport, replies: int) -> bool:
    """The agent started speaking reply `replies` (the greeting is reply 0)."""
    return transport.output().speech_starts > replies


def _reply_over(tts: RecordingTextToSpeech, transport: LoopbackTransport, replies: int) -> bool:
    """The model finished `replies` replies (the greeting is reply 0) and the agent fell silent."""
    output = transport.output()
    if tts.replies_completed < replies or output.speech_starts == 0 or output.speaking:
        return False
    # Silent for a moment, not between two lines of one reply (a read-back and its question).
    settled = time.monotonic() - output.last_silence_at >= _SETTLED_S
    silent_since_reply = output.last_silence_at > tts.last_reply_completed_at and settled
    return silent_since_reply or time.monotonic() - tts.last_reply_completed_at > _SILENT_REPLY_S


async def _wait_until(condition: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + _REPLY_TIMEOUT_S
    while not condition():
        if time.monotonic() > deadline:
            raise ConversationStalledError(f"timed out waiting for {what}")
        await asyncio.sleep(_POLL_S)
