"""Keeps the caller's turn open a little when the speech-to-text ends it on an unfinished sentence.

A provider that proposes turn ends can close a turn by its own confidence while the caller is
still thinking. Pipecat's external turn stop strategy resolves those proposals; this one delays
that decision, and only for an unfinished sentence (`unfinished_phrase`). Every other turn ends
exactly as Pipecat ends it. A predicted end of turn (`STT_EAGER_EOT_THRESHOLD`) uses Pipecat's
eager strategy, which is left as it is.
"""

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass

from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    ProposedUserStartedSpeakingFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.services.stt_service import STTService
from pipecat.turns.types import ProcessFrameResult
from pipecat.turns.user_stop import ExternalUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from voice_call_agent.observability.pipeline_observers import (
    HeldTurnContinuedFrame,
    TurnHeldFrame,
)

UNFINISHED_HOLD_SECS = 2.5
"""How much longer an unfinished sentence keeps the turn open. In a practice call (2026-12-29)
callers went on 0.4 to 1.9 s after such a turn was closed."""
MAX_HOLDS_PER_TURN = 2
"""A turn that keeps stopping on open words is held this many times at most."""


@dataclass(frozen=True)
class TurnHold:
    """What is held and for how long."""

    is_unfinished: Callable[[str], bool]
    hold_secs: float = UNFINISHED_HOLD_SECS


class HoldingTurnStopStrategy(ExternalUserTurnStopStrategy):
    """Pipecat's external turn stop, delayed while the caller's sentence is unfinished.

    A voice the local VAD still hears when the time runs out is waited for, as long again at
    most: the speech-to-text takes a moment to say that the caller went on.
    """

    def __init__(self, hold: TurnHold) -> None:
        super().__init__()
        self._hold_rule = hold
        self._said: list[str] = []
        self._holds = 0
        self._released = False
        self._went_on = False
        self._waiting: asyncio.Task[None] | None = None
        self._quiet = asyncio.Event()
        self._quiet.set()

    async def handle_user_turn_started(self) -> None:
        await self._forget()
        await super().handle_user_turn_started()  # type: ignore[no-untyped-call]  # Pipecat.

    async def handle_user_turn_stopped(self) -> None:
        await self._forget()
        await super().handle_user_turn_stopped()  # type: ignore[no-untyped-call]  # Pipecat.

    async def cleanup(self) -> None:
        await self._stop_waiting()
        await super().cleanup()  # type: ignore[no-untyped-call]  # Pipecat.

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._quiet.clear()
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._quiet.set()
        elif isinstance(frame, ProposedUserStartedSpeakingFrame | UserStartedSpeakingFrame):
            await self._caller_speaks()
        elif isinstance(frame, TranscriptionFrame):
            self._said.append(frame.text)
        elif isinstance(frame, EndFrame | CancelFrame):
            await self._stop_waiting()
        return await super().process_frame(frame)

    async def trigger_user_turn_stopped(
        self, *, enable_user_speaking_frames: bool | None = None
    ) -> None:
        if self._waiting is not None:
            return  # Pipecat asks again on every tick while the turn is open.
        if self._must_hold():
            if not self._holds:
                await self.push_frame(TurnHeldFrame())
            self._holds += 1
            self._waiting = self.create_task(
                self._end_later(enable_user_speaking_frames), f"{self}::_end_later"
            )
            return
        await super().trigger_user_turn_stopped(
            enable_user_speaking_frames=enable_user_speaking_frames
        )

    def _must_hold(self) -> bool:
        if self._released or self._holds >= MAX_HOLDS_PER_TURN:
            return False
        return self._hold_rule.is_unfinished(" ".join(self._said))

    async def _end_later(self, enable_user_speaking_frames: bool | None) -> None:
        await asyncio.sleep(self._hold_rule.hold_secs)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._quiet.wait(), self._hold_rule.hold_secs)
        # From here on the turn ends: nothing cancels this task half way.
        self._waiting, self._released = None, True
        await super().trigger_user_turn_stopped(
            enable_user_speaking_frames=enable_user_speaking_frames
        )

    async def _caller_speaks(self) -> None:
        self._released = False
        if self._waiting is None:
            return
        await self._stop_waiting()
        if not self._went_on:
            self._went_on = True
            await self.push_frame(HeldTurnContinuedFrame())

    async def _stop_waiting(self) -> None:
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            await self.task_manager.cancel_task(waiting)

    async def _forget(self) -> None:
        await self._stop_waiting()
        self._said, self._holds = [], 0
        self._released = self._went_on = False


def with_turn_hold(
    strategies: UserTurnStrategies | None, hold: TurnHold
) -> UserTurnStrategies | None:
    """A service's recommended strategies, holding unfinished sentences. Only Pipecat's external
    stop strategy is replaced: local turn detection and the eager strategy stay as they are."""
    if strategies is not None and [type(s) for s in strategies.stop or []] == [
        ExternalUserTurnStopStrategy
    ]:
        strategies.stop = [HoldingTurnStopStrategy(hold)]
    return strategies


def hold_unfinished_turns(stt: FrameProcessor, hold: TurnHold) -> None:
    """Makes the speech-to-text of any provider recommend strategies that hold.

    The recommendation is where Pipecat lets the service choose how its turns end, and passing
    strategies to the aggregator instead would override every service's own.
    """
    if not isinstance(stt, STTService):
        return  # It recommends nothing.
    recommend = stt.service_metadata_frame

    def recommend_with_hold() -> object:
        frame = recommend()
        frame.user_turn_strategies = with_turn_hold(frame.user_turn_strategies, hold)
        return frame

    stt.service_metadata_frame = recommend_with_hold  # type: ignore[method-assign, assignment]
