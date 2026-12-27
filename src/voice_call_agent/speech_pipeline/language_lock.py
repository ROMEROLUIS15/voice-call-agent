"""Locks a call's language on the caller's first final transcript of at least two words, and
corrects a wrong lock.

The business's greeting is said in the call's starting locale. The language the speech-to-text
detects in the caller's first final transcript of at least two words decides the call: when it is
another supported locale, the model's role, the current node's task and the voice switch to it
before that transcript reaches the model, so the reply to that turn is already in that language.
The speech-to-text is then locked to the caller's language, whichever it is. One misdetected turn
must not lock the call for good: two turns in a row of at least three words detected in the other
supported locale move it there the same way, any number of times. Pipecat applies each change
through its own frames: the model's system instruction persists until changed (Flows sends a
node's role the same way), and the task the model was given in the earlier locale is replaced in
the conversation, in place, by the task in the caller's language, so no instruction in the earlier
language is left for the model to follow; the greeting and every other message stay. A caller
who asks for the other language moves the call at once (`ask`, `booking_flow.language_request`).
"""

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass, field

# Pipecat types its universal context messages with the OpenAI message shapes.
from openai.types.chat import ChatCompletionDeveloperMessageParam
from pipecat.frames.frames import (
    Frame,
    LLMMessagesTransformFrame,
    LLMUpdateSettingsFrame,
    STTUpdateSettingsFrame,
    TranscriptionFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContextMessage
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.settings import LLMSettings, STTSettings, TTSSettings
from pipecat.transcriptions.language import Language

from voice_call_agent.booking_flow.language_request import LanguageAnswer
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

MIN_WORDS_TO_LOCK = 2
"""A final transcript with fewer words moves the call to its language for the reply but does not
lock it: the speech-to-text can misdetect the language of a one-word "OK" or "Hi", which sound
alike in both languages; the first longer turn then locks the call, back if needed. "Hello."
from an English caller is answered in English; a misdetected "OK" costs one reply."""

MIN_WORDS_TO_CORRECT = 3
"""Words a turn needs to count for or against a locked language: a shorter one, such as a name or
a "yes please", says too little about what the caller speaks."""
TURNS_TO_CORRECT = 2
"""Turns in a row in the other language that move a locked call: one can be misdetected."""

_LANGUAGE_NAMES = {"spanish": "es", "english": "en"}
"""A model may name the language instead of giving its code."""

_WORD = re.compile(r"\w+(?:['\u2019]\w+)*")
"""A word in any script; a contraction such as "I'd" (straight or curly apostrophe) is one."""


@dataclass(frozen=True)
class ModelInstructions:
    """What the model is told in a locale."""

    system_instruction: str
    task: str | None
    """The current node's task; `None` for a call without a booking flow."""
    replaces: frozenset[str] = field(default_factory=frozenset)
    """The tasks the model was given before, in the earlier locale: `task` takes their place in
    the conversation."""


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


Switch = Callable[[str, str, bool], LanguageSwitch]
"""Moves a call from its current locale to the caller's: `(caller, current, lock)`."""


def language_switch(
    *,
    instructions_in: Callable[[str], ModelInstructions],
    tts_settings_for: Callable[[str], TTSSettings],
    stt_settings_for: Callable[[str], STTSettings],
    on_locked: Callable[[str], None],
) -> Switch:
    """A call's switch. `instructions_in` moves the call's content to another locale and says
    what the model is told in it; `on_locked` records the locale the call is locked to."""

    def switch(caller: str, current: str, lock: bool) -> LanguageSwitch:
        upstream: tuple[Frame, ...] = ()
        if lock:
            on_locked(caller)
            upstream = (STTUpdateSettingsFrame(delta=stt_settings_for(caller)),)
        if caller == current:
            return LanguageSwitch(upstream=upstream)
        told = instructions_in(caller)
        downstream: list[Frame] = [
            LLMUpdateSettingsFrame(delta=LLMSettings(system_instruction=told.system_instruction))
        ]
        if told.task is not None:
            # No reply is being generated: the start of the caller's turn interrupted it. The
            # user aggregator rewrites the conversation before the transcript runs the model.
            replaced = task_in_place(told.replaces, told.task)
            downstream.append(LLMMessagesTransformFrame(transform=replaced, run_llm=False))
        downstream.append(TTSUpdateSettingsFrame(delta=tts_settings_for(caller)))
        return LanguageSwitch(tuple(downstream), upstream)

    return switch


def task_in_place(
    earlier: frozenset[str], task: str
) -> Callable[[list[LLMContextMessage]], list[LLMContextMessage]]:
    """Rewrites a conversation so `task` stands where the latest of the `earlier` tasks was and
    none of the others remain; appended when none is there. Every other message stays."""
    replacement = ChatCompletionDeveloperMessageParam(role="developer", content=task)

    def transform(messages: list[LLMContextMessage]) -> list[LLMContextMessage]:
        given = [index for index, message in enumerate(messages) if _is_task(message, earlier)]
        if not given:
            return [*messages, replacement]
        latest = given[-1]
        return [
            replacement if index == latest else message
            for index, message in enumerate(messages)
            if index == latest or index not in given
        ]

    return transform


def _is_task(message: LLMContextMessage, tasks: frozenset[str]) -> bool:
    if not isinstance(message, dict) or message.get("role") != "developer":
        return False
    content = message.get("content")
    return isinstance(content, str) and content in tasks


def _report_change(current: str, caller: str, *, cause: str) -> None:
    code = ErrorCode.CALL_LANGUAGE_CHANGED
    report_error(code, from_locale=current, to_locale=caller, cause=cause)


class LanguageLock(FrameProcessor):
    """Between the speech-to-text and the user aggregator: follows the caller's language until
    their first turn of `MIN_WORDS_TO_LOCK` words or more, which locks it; `TURNS_TO_CORRECT`
    turns in a row in the other one move the lock."""

    def __init__(self, *, locale: str, supported: Collection[str], switch: Switch) -> None:
        super().__init__()
        self._locale = locale
        self._supported = supported
        self._switch = switch
        self._locked = False
        self._other_turns = 0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if direction is FrameDirection.DOWNSTREAM and isinstance(frame, TranscriptionFrame):
            await (self._correct if self._locked else self._lock)(frame)
        await self.push_frame(frame, direction)

    async def _lock(self, transcript: TranscriptionFrame) -> None:
        if transcript.language is None:
            report_error(ErrorCode.CALLER_LANGUAGE_NOT_DETECTED, locale=self._locale)
            return
        caller = caller_locale(transcript.language, self._supported, self._locale)
        self._locked = len(_WORD.findall(transcript.text)) >= MIN_WORDS_TO_LOCK
        await self._move(caller, self._locked)

    async def _correct(self, transcript: TranscriptionFrame) -> None:
        """Counts the turns in a row in the other language. A short turn, or one without a
        supported language, says nothing either way."""
        language = transcript.language
        if language is None or len(_WORD.findall(transcript.text)) < MIN_WORDS_TO_CORRECT:
            return
        if not (spoken := caller_locale(language, self._supported, "")):
            return
        self._other_turns = 0 if spoken == self._locale else self._other_turns + 1
        if self._other_turns < TURNS_TO_CORRECT:
            return
        self._other_turns = 0
        _report_change(self._locale, spoken, cause="two_turns")
        await self._move(spoken, lock=True)

    async def ask(self, requested: str) -> LanguageAnswer:
        """The caller asked for `requested`: the call moves to it at once, whatever the turn's
        length, and stays locked to it; `_correct` still applies afterwards."""
        code = requested.strip().lower().split("-", 1)[0]
        wanted = _LANGUAGE_NAMES.get(code, code)
        if wanted not in self._supported:
            return LanguageAnswer.UNSUPPORTED
        if wanted == self._locale and self._locked:
            return LanguageAnswer.SAME
        if wanted != self._locale:
            _report_change(self._locale, wanted, cause="asked")
        self._locked, self._other_turns = True, 0
        await self._move(wanted, lock=True)
        return LanguageAnswer.MOVED

    async def _move(self, caller: str, lock: bool) -> None:
        switch = self._switch(caller, self._locale, lock)
        self._locale = caller
        for frame in switch.downstream:
            await self.push_frame(frame, FrameDirection.DOWNSTREAM)
        for frame in switch.upstream:
            await self.push_frame(frame, FrameDirection.UPSTREAM)
