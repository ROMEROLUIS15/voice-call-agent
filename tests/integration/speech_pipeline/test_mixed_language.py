"""A caller who goes on in the other language is followed although the speech-to-text tags their
turns wrongly, names the day in either language and, when they ask for the language, is not asked
again for what they said (ADR 0021)."""

from typing import ClassVar

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transcriptions.language import Language

from evals.conversation_harness.scripted_language_model import (
    SCRIPTED_REPLY,
    ScriptedLanguageModel,
)
from tests.browser_peer import reported_error_codes
from tests.integration.speech_pipeline.booking_call import a_booking_call
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome

_SPANISH_FIRST = "Hola, buenas tardes, quisiera una información."
_WEEKDAY_IN_ENGLISH = (
    "I would like a haircut on Tuesday at four in the afternoon, my name is Ana Example."
)
_BOOK_IT = "Yes, that is right, please book it."
_REQUEST_IN_SPANISH = "Quiero un corte para el martes a las cuatro, a nombre de Ana Ejemplo."
_ASKS_FOR_ENGLISH = "Can we speak English, please?"


async def test_english_turns_tagged_as_spanish_move_the_call_and_the_day_is_taken() -> None:
    contents = load_supported_contents()
    spanish, english = contents["es"], contents["en"]
    with reported_error_codes() as codes:
        async with a_booking_call(
            answer_wait_secs=60, contents=contents, asks_nothing=(_SPANISH_FIRST,)
        ) as call:
            await call.line_said("Hola")
            await call.says(_SPANISH_FIRST, Language.ES)
            await call.line_said(SCRIPTED_REPLY)
            # The model passes the weekday in Spanish, the call's language.
            await call.says(_WEEKDAY_IN_ENGLISH, Language.ES)
            await call.line_said(spanish.read_back_question)
            await call.says(_BOOK_IT, Language.ES)  # The second in a row: the call moves.
            await call.line_said(english.read_back_question)
            assert call.close_call.await_count == 0
            await call.says("Yes, that is right.", Language.ES)
            await call.line_said("anything else")
    assert call.trace.locked_locale == "en"
    assert call.trace.outcome is CallOutcome.BOOKED
    assert "DAY_NOT_SAID" not in codes
    assert codes.count("CALL_LANGUAGE_CHANGED") == 1
    assert codes.count("CALLER_LANGUAGE_TAG_OVERRULED") == 3


async def test_spanish_turns_with_english_names_leave_the_call_in_spanish() -> None:
    contents = load_supported_contents()
    turns = (
        "Para el señor Will Smith, por favor.",
        "Quiero el Haircut and beard para mi hijo.",
    )
    with reported_error_codes() as codes:
        async with a_booking_call(
            answer_wait_secs=60, contents=contents, asks_nothing=(_SPANISH_FIRST, *turns)
        ) as call:
            await call.line_said("Hola")
            for turn in (_SPANISH_FIRST, *turns):
                await call.says(turn, Language.ES)
                await call.line_said(SCRIPTED_REPLY)
    assert call.trace.locked_locale == "es"
    assert "CALL_LANGUAGE_CHANGED" not in codes
    assert "CALLER_LANGUAGE_TAG_OVERRULED" not in codes


class _CountingModel(ScriptedLanguageModel):
    runs: ClassVar[list[str]] = []

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, LLMContextFrame):
            self.runs.append(self._settings.system_instruction or "")
        await super().process_frame(frame, direction)


async def test_a_request_said_before_asking_for_english_goes_on_to_the_read_back() -> None:
    contents = load_supported_contents()
    english = contents["en"]
    _CountingModel.runs.clear()
    async with a_booking_call(
        answer_wait_secs=60,
        contents=contents,
        model=_CountingModel,
        asks_nothing=(_REQUEST_IN_SPANISH,),  # Answered with a line: nothing was done yet.
        asks_for={_ASKS_FOR_ENGLISH: "en"},
        asked_already=(_REQUEST_IN_SPANISH,),
    ) as call:
        await call.line_said("Hola")
        await call.says(_REQUEST_IN_SPANISH, Language.ES)
        await call.line_said(SCRIPTED_REPLY)
        await call.says(_ASKS_FOR_ENGLISH, Language.ES)
        await call.line_said(english.read_back_question)
        # The request, the change and one run after it, in the new language.
        assert len(_CountingModel.runs) == 3
        assert _CountingModel.runs[-1].startswith(english.booking_prompt.split("{")[0])
        await call.says("Yes, that is right.", Language.EN)
        await call.line_said("anything else")
    assert call.trace.locked_locale == "en"
    assert call.trace.outcome is CallOutcome.BOOKED
    assert english.language_changed not in call.tts.code_lines
