"""A call locked to the wrong language by one misdetected turn moves to the caller's after two
clear turns in it, and books in it (ADR 0021)."""

from pipecat.transcriptions.language import Language

from tests.browser_peer import reported_error_codes
from tests.integration.speech_pipeline.booking_call import a_booking_call
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome
from voice_call_agent.speech_pipeline.unheard_caller import CallerWaits

_MISHEARD = "Good morning, quick question."  # No words that show its language.
_FIRST_IN_ENGLISH = "Are you open for walk ins?"
_REQUEST = "A haircut tomorrow at four in the afternoon, my name is Ana Example."


async def test_a_wrongly_locked_call_moves_to_the_callers_language_and_books_in_it() -> None:
    contents = load_supported_contents()
    english = contents["en"]
    with reported_error_codes() as codes:
        async with a_booking_call(
            answer_wait_secs=60,
            contents=contents,
            locale="en",
            asks_nothing=(_MISHEARD, _FIRST_IN_ENGLISH),
        ) as call:
            await call.line_said("Hola")
            await call.says(_MISHEARD, Language.ES)  # Locks Spanish on a full sentence.
            await call.line_said("Te escucho")
            await call.says(_FIRST_IN_ENGLISH, Language.EN)
            await call.line_said("Te escucho")
            await call.says(_REQUEST, Language.EN)  # The second in a row: the call moves.
            await call.line_said(english.read_back_question)
            await call.says("Yes, that's right, please book it.", Language.EN)
            await call.line_said("anything else")
    assert call.trace.locked_locale == "en"
    assert call.trace.outcome is CallOutcome.BOOKED
    assert codes.count("CALL_LANGUAGE_CHANGED") == 1
    assert any(line.startswith("To confirm: Haircut") for line in call.tts.code_lines)
    assert not any(line.startswith("Para confirmar") for line in call.tts.code_lines)


async def test_a_correction_at_the_confirm_step_reads_back_again_before_booking() -> None:
    contents = load_supported_contents()
    spanish, english = contents["es"], contents["en"]
    others = ("Sorry, I did not get that.", "Can you say that in English?")
    waits = CallerWaits(silence_secs=60.0, unheard_secs=0.3)
    with reported_error_codes() as codes:
        async with a_booking_call(
            answer_wait_secs=60, caller_waits=waits, contents=contents, asks_nothing=others
        ) as call:
            await call.line_said("Hola")
            await call.says(call.turns[0], Language.ES)
            await call.line_said(spanish.read_back_question)
            await call.says(others[0], Language.EN)
            await call.line_said("Te escucho")
            # The second in a row, said over the reply that may still be starting.
            await call.says(others[1], Language.EN)
            await call.line_said("Te escucho")  # The scripted reply, the same in any language.
            assert codes.count("CALL_LANGUAGE_CHANGED") == 1
            assert call.close_call.await_count == 0
            await call.voice_without_words()
            await call.line_said(english.not_heard)
            await call.says("Yes, that is right.", Language.EN)
            # What the caller heard was in the other language: it is read back again first.
            await call.line_said(english.read_back_question)
            assert call.close_call.await_count == 0
            assert not any(line.startswith("All set") for line in call.tts.code_lines)
            await call.says("Yes, that is right.", Language.EN)
            await call.line_said("anything else")
    assert call.trace.locked_locale == "en"
    assert call.trace.outcome is CallOutcome.BOOKED
    assert any(line.startswith("All set") for line in call.tts.code_lines)


async def test_the_goodbye_speaks_the_corrected_language() -> None:
    contents = load_supported_contents()
    english = contents["en"]
    others = ("No, nothing else for me today.", "That is all, thank you very much.")
    async with a_booking_call(answer_wait_secs=2.0, contents=contents, asks_nothing=others) as call:
        await call.book()
        await call.says(others[0], Language.EN)
        await call.line_said("Te escucho")
        await call.says(others[1], Language.EN)
        await call.task  # Nobody answers: the code says goodbye and hangs up.
    assert call.trace.locked_locale == "en"
    goodbye = english.goodbye.format(business_name=call.business)
    assert call.last_line in (goodbye, english.last_goodbye)


_ASKS = "Can we speak English, please?"


async def test_a_caller_who_asks_for_english_hears_the_read_back_again_and_then_books() -> None:
    contents = load_supported_contents()
    english = contents["en"]
    with reported_error_codes() as codes:
        async with a_booking_call(
            answer_wait_secs=60, contents=contents, asks_for={_ASKS: "en"}
        ) as call:
            await call.line_said("Hola")
            await call.says(call.turns[0], Language.ES)
            await call.line_said(contents["es"].read_back_question)
            await call.says(_ASKS, Language.EN)
            await call.line_said(english.read_back_question)  # Read back again, in English.
            assert call.close_call.await_count == 0
            await call.says("Yes, that is right.", Language.EN)
            await call.line_said("anything else")
    assert call.trace.locked_locale == "en"
    assert call.trace.outcome is CallOutcome.BOOKED
    assert codes.count("CALL_LANGUAGE_CHANGED") == 1
    read_backs = [line for line in call.tts.code_lines if line.startswith("To confirm: Haircut")]
    assert len(read_backs) == 1


async def test_an_unsupported_language_is_answered_by_the_code_and_the_call_goes_on() -> None:
    contents = load_supported_contents()
    asks = "¿Podemos hablar en francés?"
    async with a_booking_call(
        answer_wait_secs=60, contents=contents, asks_for={asks: "fr"}
    ) as call:
        await call.line_said("Hola")
        await call.says(call.turns[0], Language.ES)
        await call.line_said(contents["es"].read_back_question)
        await call.says(asks, Language.ES)
        await call.line_said(contents["es"].language_unsupported)
        await call.says(call.turns[1], Language.ES)
        await call.line_said("¿Algo más")
    assert call.trace.locked_locale == "es"
    assert call.trace.outcome is CallOutcome.BOOKED
