"""Locks a call's language on the caller's first final transcript.

The business's greeting is said in the call's starting locale. The language the speech-to-text
detects in the caller's first final transcript decides the rest of the call: when it is another
supported locale, the model's role, the current node's task and the voice switch to it before
that transcript reaches the model, so the reply to the first turn is already in that language.
The speech-to-text is then locked to the caller's language, whichever it is, and nothing switches
again in the call. Pipecat applies each change through its own settings frames: the model's
system instruction persists until changed (Flows sends a node's role the same way).
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass

# Pipecat types its universal context messages with the OpenAI message shapes.
from openai.types.chat import ChatCompletionDeveloperMessageParam
from pipecat.frames.frames import (
    Frame,
    LLMMessagesAppendFrame,
    LLMUpdateSettingsFrame,
    STTUpdateSettingsFrame,
    TranscriptionFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import LLMSettings, STTSettings, TTSSettings
from pipecat.transcriptions.language import Language

from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode


@dataclass(frozen=True)
class ModelInstructions:
    """What the model is told in a locale."""

    system_instruction: str
    task: str | None
    """The current node's task; `None` for a call without a booking flow."""


@dataclass(frozen=True)
class LanguageSwitch:
    """The frames that move a call to the caller's language."""

    downstream: tuple[Frame, ...] = ()
    """To the model and the voice, ahead of the caller's transcript."""
    upstream: tuple[Frame, ...] = ()
    """To the speech-to-text."""


def caller_locale(language: Language, supported: Collection[str], current: str) -> str:
    """The supported locale of a detected language (`en-US` is `en`); the current otherwise."""
    base = str(language.value).split("-", 1)[0].lower()
    return base if base in supported else current


def language_switch(
    *,
    locale: str,
    instructions_in: Callable[[str], ModelInstructions],
    tts_settings_for: Callable[[str], TTSSettings],
    stt_settings_for: Callable[[str], STTSettings],
    on_locked: Callable[[str], None],
) -> Callable[[str], LanguageSwitch]:
    """The switch of a call that starts in `locale`. `instructions_in` moves the call's content
    to another locale and says what the model is told in it; `on_locked` records the locale."""

    def switch(caller: str) -> LanguageSwitch:
        on_locked(caller)
        upstream: tuple[Frame, ...] = (STTUpdateSettingsFrame(delta=stt_settings_for(caller)),)
        if caller == locale:
            return LanguageSwitch(upstream=upstream)
        told = instructions_in(caller)
        downstream: list[Frame] = [
            LLMUpdateSettingsFrame(delta=LLMSettings(system_instruction=told.system_instruction))
        ]
        if told.task is not None:
            task = ChatCompletionDeveloperMessageParam(role="developer", content=told.task)
            downstream.append(LLMMessagesAppendFrame([task], run_llm=False))
        downstream.append(TTSUpdateSettingsFrame(delta=tts_settings_for(caller)))
        return LanguageSwitch(tuple(downstream), upstream)

    return switch


class LanguageLock(FrameProcessor):
    """Between the speech-to-text and the user aggregator: locks the call's language once."""

    def __init__(
        self, *, locale: str, supported: Collection[str], switch: Callable[[str], LanguageSwitch]
    ) -> None:
        super().__init__()
        self._locale = locale
        self._supported = supported
        self._switch = switch
        self._locked = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if (
            not self._locked
            and direction is FrameDirection.DOWNSTREAM
            and isinstance(frame, TranscriptionFrame)
        ):
            await self._lock(frame)
        await self.push_frame(frame, direction)

    async def _lock(self, transcript: TranscriptionFrame) -> None:
        if transcript.language is None:
            report_error(ErrorCode.CALLER_LANGUAGE_NOT_DETECTED, locale=self._locale)
            return
        self._locked = True
        switch = self._switch(caller_locale(transcript.language, self._supported, self._locale))
        for frame in switch.downstream:
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)
        for frame in switch.upstream:
            await self.push_frame(frame, FrameDirection.UPSTREAM)
