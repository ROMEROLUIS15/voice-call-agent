"""Whether the caller heard a goodbye whole, counting a voice that brought no turn.

The speech-to-text can miss speech the service's own VAD heard (a stalled provider), so over a
goodbye a voice alone is enough to keep the call open; it does not cut the line, which a cough
would. A read-back keeps the turn-only rule (`LineHearing`): noise would read it again and block
the booking. Only Pipecat's frames are read, never a provider's.

A voice that never brings words (a television) must not repeat goodbyes for ever: until something
is transcribed, the next goodbye ignores the VAD and ends the call once said.
"""

from collections.abc import Awaitable, Callable

from loguru import logger
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import FramePushed

from voice_call_agent.speech_pipeline.line_hearing import LineHearing


class GoodbyeHearing(LineHearing):
    """The state of the last goodbye: heard whole, or spoken over by a turn or a voice."""

    def __init__(self, *, words: Callable[[], str], call_id: str) -> None:
        """`words` gives everything transcribed of the caller so far."""
        super().__init__()
        self._words = words
        self._log = logger.bind(call_id=call_id)
        self._voice = False
        self._voice_over = False
        self._turn_over = False
        self._capped = False
        self._marked = False
        self._words_when_spoken_over: str | None = None

    def voice_unanswered(self) -> bool:
        """A goodbye was spoken over and nothing has been transcribed since."""
        return self._words_when_spoken_over == self._words()

    def arm(self, on_heard: Callable[[], Awaitable[None]] | None = None) -> None:
        self._capped = self.voice_unanswered()
        super().arm(on_heard)
        self._voice_over = self._turn_over = self._marked = False

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._voice = True
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._voice = False
        elif isinstance(frame, UserStartedSpeakingFrame) and self._playing:
            self._turn_over = True
        elif isinstance(frame, BotStoppedSpeakingFrame) and self._playing:
            self._judge()
        await super().on_push_frame(data)
        # Also a voice that was already there when the line started.
        if self._playing and (self._voice or self._turn_over):
            self._voice_over = self._voice_over or self._voice
            if not self._marked:  # At the first sign: words transcribed later reset the cap.
                self._marked, self._words_when_spoken_over = True, self._words()

    def _judge(self) -> None:
        """The goodbye finished playing: a voice over it means it was not heard."""
        if self._turn_over or self._spoken_over:
            self._log.info("goodbye spoken over by a turn")
        elif self._capped:
            self._log.info("ending on a capped goodbye: no words since a voice over the last one")
        elif self._voice_over:
            self._spoken_over = True
            self._log.info("goodbye spoken over by a voice alone")
