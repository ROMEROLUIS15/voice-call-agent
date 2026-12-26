"""Whether the caller heard a line of the code whole.

A line spoken over was not heard: a "sí" said over a read-back confirms nothing, and a goodbye
spoken over does not end the call.
"""

from collections.abc import Awaitable, Callable

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed


class LineHearing(BaseObserver):
    """The state of the last read-back: queued, playing, spoken over."""

    def __init__(self) -> None:
        super().__init__(observe_every_push=False)
        self._queued = False
        self._playing = False
        self._spoken_over = False
        self._other_language = False
        self._over_from_start = False
        self._caller_speaking = False
        self._bot_speaking = False
        self._on_heard: Callable[[], Awaitable[None]] | None = None

    def arm(self, on_heard: Callable[[], Awaitable[None]] | None = None) -> None:
        """A line is queued: it is heard only if it plays to its end uninterrupted.

        `on_heard` runs when it did, and never once the caller spoke after this: the line may
        have been dropped before it started, and what plays next is another one."""
        self._queued, self._playing, self._spoken_over = True, False, False
        self._over_from_start = self._other_language = False
        self._on_heard = on_heard
        if on_heard is not None and self._bot_speaking:
            # Queued behind a line still playing: both end with one "bot stopped speaking".
            self._queued, self._playing = False, True
            self._spoken_over = self._over_from_start = self._caller_speaking

    def language_changed(self) -> None:
        """The call moved to another language: what was read back before does not count."""
        self._other_language = True

    def heard(self) -> bool:
        """The caller heard the last read-back whole (true while there was none)."""
        return self.missed() is None

    def missed(self) -> str | None:
        """Why the caller did not hear the last read-back whole: it never started playing
        (`not_played`), they were already speaking when it started (`caller_was_speaking`),
        they spoke while it played (`spoken_over`) or the call has changed language since
        (`other_language`); `None` when they heard it."""
        if self._other_language:
            return "other_language"
        if self._queued:
            return "not_played"
        if self._spoken_over:
            return "caller_was_speaking" if self._over_from_start else "spoken_over"
        return None

    async def on_push_frame(self, data: FramePushed) -> None:
        frame = data.frame
        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
            if self._queued:
                # A caller still talking when it starts (their turn went on while the proposal
                # was being made) speaks over it from its first word.
                self._queued, self._playing = False, True
                self._spoken_over = self._over_from_start = self._caller_speaking
        elif isinstance(frame, UserStartedSpeakingFrame):
            self._caller_speaking = True
            self._spoken_over = self._spoken_over or self._playing
            self._on_heard = None
        elif isinstance(frame, UserStoppedSpeakingFrame):
            self._caller_speaking = False
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            heard = self._playing and not self._spoken_over
            self._playing = False
            on_heard = self._on_heard
            if heard and on_heard is not None:
                self._on_heard = None
                await on_heard()
