"""A turn that stops on an unfinished sentence is kept open a little, with Pipecat's own pieces:
a speech-to-text that proposes turns, the user aggregator and its turn strategies."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import cast

from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    STTMetadataFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transcriptions.language import Language
from pipecat.turns.user_turn_strategies import (
    EagerUserTurnStrategies,
    ExternalUserTurnStrategies,
    UserTurnStrategies,
)
from pipecat.workers.runner import WorkerRunner

from evals.conversation_harness.scripted_speech import ScriptedSpeechToText
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.speech_pipeline.turn_hold import (
    HoldingTurnStopStrategy,
    TurnHold,
    hold_unfinished_turns,
    with_turn_hold,
)
from voice_call_agent.speech_pipeline.unfinished_phrase import unfinished_phrases

_HOLD = 0.8
_UNHELD = 0.4
_UNFINISHED = unfinished_phrases(load_supported_contents().values())


@dataclass
class Heard(FrameProcessor):
    """What leaves the user aggregator."""

    replies: list[tuple[float, str]] = field(default_factory=list)
    starts: int = 0
    stops: int = 0
    interruptions: int = 0

    def __post_init__(self) -> None:
        super().__init__()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            message = cast(dict[str, object], frame.context.get_messages()[-1])
            self.replies.append((time.monotonic(), str(message["content"])))
        self.starts += isinstance(frame, UserStartedSpeakingFrame)
        self.stops += isinstance(frame, UserStoppedSpeakingFrame)
        self.interruptions += isinstance(frame, InterruptionFrame)
        await self.push_frame(frame, direction)


@dataclass
class Turns:
    stt: ScriptedSpeechToText
    heard: Heard
    worker: PipelineWorker

    @property
    def said(self) -> list[str]:
        return [text for _, text in self.heard.replies]

    async def says(self, text: str) -> float:
        """One turn as Flux proposes it; returns when its end was proposed."""
        await self.stt.caller_says(text, Language.ES)
        return time.monotonic()


@asynccontextmanager
async def a_pipeline(hold_secs: float = _HOLD) -> AsyncIterator[Turns]:
    stt, heard = ScriptedSpeechToText(Language.ES), Heard()
    hold_unfinished_turns(stt, TurnHold(_UNFINISHED, hold_secs))
    aggregators = LLMContextAggregatorPair(LLMContext())
    worker = PipelineWorker(Pipeline([stt, aggregators.user(), heard]))
    runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
    await runner.add_workers(worker)
    task = asyncio.create_task(runner.run())
    await asyncio.sleep(0.1)  # The metadata frame applies the strategies.
    try:
        yield Turns(stt, heard, worker)
    finally:
        await worker.cancel()
        await asyncio.wait_for(task, timeout=5)


async def test_a_finished_sentence_ends_with_no_added_delay() -> None:
    async with a_pipeline(hold_secs=5.0) as turns:
        await turns.says("el viernes a las tres")
        await asyncio.sleep(_UNHELD)
        assert turns.said == ["el viernes a las tres"]
        assert turns.heard.stops == 1


async def test_an_unfinished_sentence_waits_and_then_ends() -> None:
    async with a_pipeline() as turns:
        proposed = await turns.says("para el")
        await asyncio.sleep(_HOLD - 0.3)
        assert turns.said == []
        assert turns.heard.stops == 0
        await asyncio.sleep(0.6)
        assert turns.said == ["para el"]
        assert turns.heard.replies[0][0] - proposed >= _HOLD - 0.05
        assert turns.heard.stops == 1


async def test_the_caller_going_on_gets_one_reply_to_both_parts() -> None:
    async with a_pipeline() as turns:
        await turns.says("para el")
        await asyncio.sleep(0.3)
        await turns.says("jueves")
        await asyncio.sleep(_HOLD + 0.3)
        assert turns.said == ["para el jueves"]
        assert (turns.heard.starts, turns.heard.stops) == (1, 1)


async def test_another_unfinished_piece_holds_again_only_up_to_a_bound() -> None:
    async with a_pipeline() as turns:
        await turns.says("para el")
        await asyncio.sleep(0.3)
        await turns.says("jueves a")
        await asyncio.sleep(0.3)
        assert turns.said == []  # Held a second time, on the whole text.
        await turns.says("las tres y")
        await asyncio.sleep(_UNHELD)
        assert turns.said == ["para el jueves a las tres y"]  # No third hold.


async def test_the_next_turn_can_be_held_again() -> None:
    async with a_pipeline(hold_secs=0.3) as turns:
        for said in ("para el", "con la"):
            await turns.says(said)
            await asyncio.sleep(0.05)
            count = len(turns.said)
            await asyncio.sleep(0.5)
            assert len(turns.said) == count + 1


async def test_the_end_of_the_call_during_a_hold_leaves_nothing_pending() -> None:
    for end in (EndFrame(), CancelFrame()):
        before = asyncio.all_tasks()
        async with a_pipeline(hold_secs=30.0) as turns:
            await turns.says("para el")
            await asyncio.sleep(0.1)
            await turns.worker.queue_frames([end])
            await asyncio.sleep(0.3)
        await asyncio.sleep(0.05)
        assert [t for t in asyncio.all_tasks() - before if not t.done()] == []


async def test_an_unfinished_interruption_cuts_the_agent_at_once() -> None:
    async with a_pipeline() as turns:
        await turns.says("pero")
        assert turns.heard.interruptions == 1
        assert turns.said == []


async def test_a_voice_still_heard_when_the_time_runs_out_is_waited_for() -> None:
    async with a_pipeline() as turns:
        await turns.says("para el")
        await asyncio.sleep(0.1)  # The turn's end reaches the aggregator first.
        await turns.stt.broadcast_frame(VADUserStartedSpeakingFrame)
        await asyncio.sleep(_HOLD + 0.3)
        assert turns.said == []
        await turns.stt.broadcast_frame(VADUserStoppedSpeakingFrame)
        await asyncio.sleep(0.2)
        assert turns.said == ["para el"]
        assert turns.heard.stops == 1


async def test_a_voice_that_never_stops_does_not_keep_the_turn_from_being_answered() -> None:
    async with a_pipeline(hold_secs=0.4) as turns:
        await turns.says("para el")
        await asyncio.sleep(0.1)  # The turn's end reaches the aggregator first.
        await turns.stt.broadcast_frame(VADUserStartedSpeakingFrame)
        await asyncio.sleep(1.2)
        assert turns.said == ["para el"]
        assert turns.heard.stops == 0  # Pipecat does not close a turn over a voice.
        await turns.stt.broadcast_frame(VADUserStoppedSpeakingFrame)
        await asyncio.sleep(0.8)
        assert turns.said == ["para el"]
        assert turns.heard.stops == 1


async def test_an_interruption_during_a_hold_does_not_change_it() -> None:
    async with a_pipeline() as turns:
        await turns.says("para el")
        await turns.worker.queue_frames([InterruptionFrame()])
        await asyncio.sleep(_HOLD + 0.3)
        assert turns.said == ["para el"]
        assert turns.heard.stops == 1


def test_only_the_external_stop_strategy_is_replaced() -> None:
    hold = TurnHold(_UNFINISHED)
    external = with_turn_hold(ExternalUserTurnStrategies(enable_interruptions=False), hold)
    assert isinstance(external, ExternalUserTurnStrategies)
    assert external.enable_interruptions is False
    assert [type(s) for s in external.stop or []] == [HoldingTurnStopStrategy]

    eager = EagerUserTurnStrategies()
    stops = eager.stop
    assert with_turn_hold(eager, hold) is eager
    assert eager.stop is stops

    local = UserTurnStrategies(stop=[])
    assert with_turn_hold(local, hold) is local
    assert with_turn_hold(None, hold) is None


def test_a_service_without_recommendation_keeps_its_behaviour() -> None:
    class Silent(ScriptedSpeechToText):
        def service_metadata_frame(self) -> STTMetadataFrame:
            frame = super().service_metadata_frame()
            frame.user_turn_strategies = None
            return frame

    stt = Silent()
    hold_unfinished_turns(stt, TurnHold(_UNFINISHED))
    assert stt.service_metadata_frame().user_turn_strategies is None
