"""A connected booking call at the practice barbershop, driven line by line."""

import asyncio
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from unittest.mock import AsyncMock

from pipecat.frames.frames import VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.transcriptions.language import Language

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.schedule_conditions import harness_clock
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from evals.golden_cases import load_golden_dataset
from tests.call_trace_factory import SERVICES
from tests.practice_catalogs import barbershop_phone_call, schedule
from voice_call_agent.call_session.business_resolution import BusinessResolved
from voice_call_agent.conversation_content.content_loader import (
    ConversationContent,
    load_conversation_content,
)
from voice_call_agent.observability.call_trace import CallTrace
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner
from voice_call_agent.speech_pipeline.turn_hold import UNFINISHED_HOLD_SECS
from voice_call_agent.speech_pipeline.unheard_caller import CallerWaits

_AUDIO = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
_NEVER_ASKS = CallerWaits(silence_secs=60.0, unheard_secs=60.0)
"""Waits no test reaches: the caller is asked again only in the tests about that."""
_QUIET_POLLS = 5
_CASE = "nothing-else-after-booking-at-a-barbershop"


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not condition():  # noqa: ASYNC110  # Polls a test double.
            await asyncio.sleep(0.01)


class RecordingTraces:
    def __init__(self) -> None:
        self.records: list[CallTrace] = []

    async def write(self, record: CallTrace) -> None:
        self.records.append(record)


@dataclass
class BookingCall:
    task: asyncio.Task[None]
    stt: ScriptedSpeechToText
    tts: RecordingTextToSpeech
    transport: LoopbackTransport
    traces: RecordingTraces
    close_call: AsyncMock
    business: str
    turns: list[str]
    _heard_before: int = 0
    """How many times the agent had started speaking when the caller last spoke."""
    _noisy_start: int = 0
    """The start of the last line a noise was made over."""

    @property
    def lines(self) -> list[str]:
        return self.tts.agent_lines

    @property
    def last_line(self) -> str:
        return self.lines[-1]

    @property
    def trace(self) -> CallTrace:
        [trace] = self.traces.records
        return trace

    async def line_said(self, text: str) -> None:
        """The agent finished saying a line that holds `text`.

        The line is recorded before it plays, so it must also have started since the caller last
        spoke, and the agent must stay quiet: two lines in a row have a gap between them."""
        output = self.transport.output()
        quiet_polls = 0

        def finished() -> bool:
            nonlocal quiet_polls
            said = any(text in line for line in self.lines[-1:])
            started = output.speech_starts > self._heard_before
            quiet_polls = quiet_polls + 1 if said and started and not output.speaking else 0
            return quiet_polls >= _QUIET_POLLS

        await until(finished)

    async def says(self, text: str, detected: Language | None = None) -> None:
        """One caller turn, after whatever the agent is saying."""
        await until(lambda: not self.transport.output().speaking)
        self._heard_before = self.transport.output().speech_starts
        await self.stt.caller_says(text, detected)

    async def says_over_the_next_line(self, text: str, detected: Language | None = None) -> None:
        """The caller speaks as soon as the agent starts its next line."""
        output = self.transport.output()
        await until(partial(_started_after, output, self._heard_before))
        self._heard_before = output.speech_starts
        await self.stt.caller_says(text, detected)

    async def makes_noise_over_the_next_line(self) -> None:
        """The service's VAD hears a voice as the agent starts its next line, and the
        speech-to-text reports no turn: a cough, a television or a stalled provider."""
        output = self.transport.output()
        await until(partial(_started_after, output, max(self._heard_before, self._noisy_start)))
        self._noisy_start = output.speech_starts
        await self.stt.broadcast_frame(VADUserStartedSpeakingFrame)
        await asyncio.sleep(0.05)
        await self.stt.broadcast_frame(VADUserStoppedSpeakingFrame)

    async def voice_without_words(self, secs: float = 0.05) -> None:
        """A voice the service's VAD hears for `secs`, with no turn from the speech-to-text,
        once the agent is quiet."""
        await until(lambda: not self.transport.output().speaking)
        await self.stt.broadcast_frame(VADUserStartedSpeakingFrame)
        await asyncio.sleep(secs)
        await self.stt.broadcast_frame(VADUserStoppedSpeakingFrame)

    async def book(self) -> None:
        """The two turns that book, up to the end of "¿Algo más en lo que pueda ayudar?"."""
        await self.line_said("Hola")
        await self.says(self.turns[0])
        await self.line_said("¿Está bien así?")
        await self.says(self.turns[1])
        await self.line_said("¿Algo más")


def _started_after(output: object, starts: int) -> bool:
    return bool(getattr(output, "speech_starts") > starts and getattr(output, "speaking"))  # noqa: B009


@asynccontextmanager
async def a_booking_call(
    *,
    answer_wait_secs: float,
    caller_waits: CallerWaits = _NEVER_ASKS,
    model: type[ScriptedLanguageModel] = ScriptedLanguageModel,
    answers_after_s: float = 0.0,
    asks_nothing: Collection[str] = ("¿Hasta qué hora atienden mañana?",),
    contents: dict[str, ConversationContent] | None = None,
    locale: str = "es",
    asks_for: Mapping[str, str] | None = None,
    asked_already: Collection[str] = (),
    unfinished_hold_secs: float = UNFINISHED_HOLD_SECS,
) -> AsyncIterator[BookingCall]:
    """`contents` are the locales the call may move to; `locale` is the one the caller's words
    for the day are in."""
    case = next(case for case in load_golden_dataset() if case.id == _CASE)
    practice, traces = schedule(), RecordingTraces()
    close_call = AsyncMock(wraps=practice.close_call)
    practice.close_call = close_call  # type: ignore[method-assign]  # Records the closing.
    session = barbershop_phone_call("CA-goodbye")
    resolution = await practice.resolve_call_business(session)
    assert isinstance(resolution, BusinessResolved)
    stt, tts = ScriptedSpeechToText(Language.ES), RecordingTextToSpeech()
    transport = LoopbackTransport()

    def create(prompt: str) -> ScriptedLanguageModel:
        return model(
            prompt,
            case.expected.tool_call,
            answers_after_s=answers_after_s,
            asks_nothing=asks_nothing,
            locale=locale,
            asks_for=asks_for,
            asked_already=asked_already,
        )

    runner = PipecatConversationRunner(
        factories=scripted_factories(stt, tts, create),
        contents=contents or {"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[traces],
        scheduling_backend=practice,
        clock=harness_clock,
        answer_wait_secs=answer_wait_secs,
        caller_waits=caller_waits,
        unfinished_hold_secs=unfinished_hold_secs,
    )
    resolved = session.resolve_business(resolution.business_id, resolution.context)
    task = asyncio.create_task(runner.run(transport, resolved, _AUDIO))
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    turns = [turn.says for turn in case.turns]
    call = BookingCall(
        task, stt, tts, transport, traces, close_call, resolution.context.name, turns
    )
    try:
        yield call
    finally:
        if not task.done():
            await transport.hang_up()
        await asyncio.wait_for(task, timeout=10)
