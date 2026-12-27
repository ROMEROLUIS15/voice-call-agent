"""A caller who is not transcribed is asked again instead of being left in silence.

The speech-to-text can miss an answer (a stalled provider, a voice it opens no turn for). While
it is the caller's turn, the code asks again soon after a voice the service's own VAD heard
brought no turn, and, for a voice the VAD also missed, after a longer silence. It uses Pipecat's
user idle detection and reads only Pipecat's frames, so it works with any entry and provider.
After a booking the wait and the goodbye are the booking flow's (`booking_flow.farewell`).
"""

from collections.abc import Callable
from dataclasses import dataclass

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    TranscriptionFrame,
    TTSSpeakFrame,
    UserIdleTimeoutUpdateFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameProcessor

from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

MAX_ASKS = 2
"""Asks in a row without a word from the caller: a television must not repeat the line for ever.
Then only the silence limit is left (`call_ending`)."""


@dataclass(frozen=True)
class CallerWaits:
    """How long the caller's turn may bring no turn of theirs before the code asks again."""

    silence_secs: float = 8.0
    """Silence, for a voice the VAD also missed. Callers' answers took p95 5.0 s and at most
    12.3 s (108 turns of practice calls, 2026-12-21)."""
    unheard_secs: float = 2.5
    """Silence after a voice the VAD heard that opened no turn."""


class UnheardCaller(BaseObserver):
    """Sets the user aggregator's idle wait from what is heard, and asks again when it runs out."""

    def __init__(
        self,
        aggregator: FrameProcessor,
        *,
        waits: CallerWaits,
        line: Callable[[], str],
        after_booking: Callable[[], bool],
    ) -> None:
        """`aggregator` is the call's user aggregator, built with `waits.silence_secs` as its idle
        timeout; `line` is what to ask, in the call's language at that moment."""
        super().__init__(observe_every_push=False)
        self._aggregator = aggregator
        self._waits = waits
        self._line = line
        self._after_booking = after_booking
        self._voice = False  # The VAD hears a voice now.
        self._unheard = False  # A voice of this caller's turn brought no words so far.
        self._bot_speaking = False
        self._turn_open = False
        self._turn_during_voice = False
        self._asks = 0
        aggregator.add_event_handler("on_user_turn_idle", self._ask_again)

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            self._asks, self._unheard = 0, False
        else:
            await self._follow(frame)

    async def _follow(self, frame: Frame) -> None:
        # A broadcast frame is seen twice (one instance each way): only changes of state count.
        if isinstance(frame, VADUserStartedSpeakingFrame) and not self._voice:
            self._voice, self._turn_during_voice = True, self._turn_open
            self._unheard = self._unheard or not self._bot_speaking
            await self._wait(0)  # Never while a voice goes on.
        elif isinstance(frame, VADUserStoppedSpeakingFrame) and self._voice:
            self._voice = False
            await self._voice_ended()
        elif isinstance(frame, UserStartedSpeakingFrame):
            self._turn_open = self._turn_during_voice = True
            await self._wait(self._waits.silence_secs)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self._turn_open = False
        elif isinstance(frame, BotStartedSpeakingFrame) and not self._bot_speaking:
            self._bot_speaking, self._unheard = True, self._voice
            if not self._voice:
                await self._wait(self._waits.silence_secs)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False

    async def _voice_ended(self) -> None:
        if self._bot_speaking:  # Said and gone while the agent spoke: not an answer.
            self._unheard = False
        unanswered = not (self._bot_speaking or self._turn_during_voice)
        await self._wait(self._waits.unheard_secs if unanswered else self._waits.silence_secs)

    async def _wait(self, seconds: float) -> None:
        if not self._after_booking():
            await self._aggregator.queue_frame(UserIdleTimeoutUpdateFrame(timeout=seconds))

    async def _ask_again(self, _aggregator: FrameProcessor) -> None:
        busy = self._voice or self._turn_open
        if busy or self._after_booking() or self._asks >= MAX_ASKS:
            return
        self._asks += 1
        report_error(
            ErrorCode.CALLER_VOICE_NOT_TRANSCRIBED
            if self._unheard
            else ErrorCode.CALLER_ASKED_AGAIN_AFTER_SILENCE
        )
        self._unheard = False
        await self._aggregator.queue_frame(TTSSpeakFrame(self._line()))
