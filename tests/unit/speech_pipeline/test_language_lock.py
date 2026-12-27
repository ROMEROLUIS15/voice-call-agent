"""The call's language is locked on the caller's first final transcript of at least two words,
before that transcript reaches the model, so the reply to that turn is already in that language;
two clear turns in a row in the other language correct a lock."""

import pytest
from openai.types.chat import (
    ChatCompletionAssistantMessageParam,
    ChatCompletionDeveloperMessageParam,
)
from pipecat.frames.frames import (
    Frame,
    InterimTranscriptionFrame,
    LLMMessagesTransformFrame,
    LLMUpdateSettingsFrame,
    STTUpdateSettingsFrame,
    TranscriptionFrame,
    TTSUpdateSettingsFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.settings import LLMSettings, STTSettings, TTSSettings
from pipecat.tests.utils import run_test
from pipecat.transcriptions.language import Language

from tests.browser_peer import reported_error_codes
from voice_call_agent.booking_flow.language_request import LanguageAnswer
from voice_call_agent.speech_pipeline.language_lock import (
    LanguageLock,
    ModelInstructions,
    caller_locale,
    language_switch,
)

SUPPORTED = ("es", "en")


def _final(text: str, language: Language | None) -> TranscriptionFrame:
    return TranscriptionFrame(text, "caller", "2026-11-20T10:00:00", language=language)


class _Switches:
    """Records each switch the lock asked for; answers like the plan of a booking call."""

    def __init__(self) -> None:
        self.locked: list[str] = []
        self.told: list[str] = []

    def instructions_in(self, locale: str) -> ModelInstructions:
        self.told.append(locale)
        return ModelInstructions(
            system_instruction=f"role {locale}",
            task=f"task {locale}",
            replaces=frozenset({"request task es", "which-day task es"}),
        )

    def lock(self, starting_locale: str = "es") -> LanguageLock:
        switch = language_switch(
            instructions_in=self.instructions_in,
            tts_settings_for=lambda locale: TTSSettings(voice=f"voice-{locale}"),
            stt_settings_for=lambda locale: STTSettings(language=locale),
            on_locked=self.locked.append,
        )
        return LanguageLock(locale=starting_locale, supported=SUPPORTED, switch=switch)


async def test_an_english_first_turn_switches_the_call_before_its_transcript_goes_on() -> None:
    switches = _Switches()
    first = _final("I'd like a haircut", Language.EN_US)
    down, up = await run_test(
        switches.lock(),
        frames_to_send=[first],
        expected_down_frames=[
            LLMUpdateSettingsFrame,
            LLMMessagesTransformFrame,
            TTSUpdateSettingsFrame,
            TranscriptionFrame,
        ],
        expected_up_frames=[STTUpdateSettingsFrame],
    )
    role, task, voice, transcript = down
    assert isinstance(role, LLMUpdateSettingsFrame)
    assert isinstance(role.delta, LLMSettings) and role.delta.system_instruction == "role en"
    assert isinstance(task, LLMMessagesTransformFrame)
    assert task.transform([]) == [{"role": "developer", "content": "task en"}]
    assert task.run_llm is False  # The transcript that follows runs the model.
    assert isinstance(voice, TTSUpdateSettingsFrame)
    assert isinstance(voice.delta, TTSSettings) and voice.delta.voice == "voice-en"
    assert transcript is first
    [hints] = up
    assert isinstance(hints, STTUpdateSettingsFrame)
    assert isinstance(hints.delta, STTSettings) and hints.delta.language == "en"
    assert switches.locked == ["en"]


async def test_a_short_turn_in_the_other_language_leaves_a_locked_call_alone() -> None:
    switches = _Switches()
    await run_test(
        switches.lock(),
        frames_to_send=[_final("Hello there", Language.EN), _final("Hola, buenas", Language.ES)],
        expected_down_frames=[
            LLMUpdateSettingsFrame,
            LLMMessagesTransformFrame,
            TTSUpdateSettingsFrame,
            TranscriptionFrame,
            TranscriptionFrame,  # Two words switch nothing back.
        ],
        expected_up_frames=[STTUpdateSettingsFrame],
    )
    assert switches.locked == ["en"]
    assert switches.told == ["en"]


async def test_a_one_word_turn_switches_without_locking_and_the_first_longer_turn_locks() -> None:
    # "Hello." gets its reply in English; a longer turn in Spanish then moves the call back and
    # locks it: a misdetected one-word turn costs one reply, never the whole call.
    switches = _Switches()
    with reported_error_codes() as codes:
        _, up = await run_test(
            switches.lock(),
            frames_to_send=[
                _final("Hello.", Language.EN),
                _final("Hola, quiero un corte", Language.ES),
            ],
            expected_down_frames=[
                LLMUpdateSettingsFrame,
                LLMMessagesTransformFrame,
                TTSUpdateSettingsFrame,
                TranscriptionFrame,
                LLMUpdateSettingsFrame,
                LLMMessagesTransformFrame,
                TTSUpdateSettingsFrame,
                TranscriptionFrame,
            ],
            expected_up_frames=[STTUpdateSettingsFrame],
        )
    assert codes == []  # A short turn is no failure of the detection.
    assert switches.told == ["en", "es"]
    assert switches.locked == ["es"]
    [hints] = up
    assert isinstance(hints, STTUpdateSettingsFrame)
    assert isinstance(hints.delta, STTSettings) and hints.delta.language == "es"


async def test_a_one_word_turn_in_the_calls_language_changes_nothing() -> None:
    switches = _Switches()
    await run_test(
        switches.lock(),
        frames_to_send=[_final("Hola.", Language.ES)],
        expected_down_frames=[TranscriptionFrame],
        expected_up_frames=[],
    )
    assert switches.told == [] and switches.locked == []


async def test_the_switch_puts_the_new_task_in_place_of_the_earlier_ones() -> None:
    switches = _Switches()
    down, _ = await run_test(
        switches.lock(),
        frames_to_send=[_final("I'd like a haircut", Language.EN)],
        expected_down_frames=[
            LLMUpdateSettingsFrame,
            LLMMessagesTransformFrame,
            TTSUpdateSettingsFrame,
            TranscriptionFrame,
        ],
        expected_up_frames=[STTUpdateSettingsFrame],
    )
    task = down[1]
    assert isinstance(task, LLMMessagesTransformFrame)
    greeting = ChatCompletionAssistantMessageParam(
        role="assistant", content="Barbería Ejemplo, buenas tardes."
    )
    tools = ChatCompletionDeveloperMessageParam(
        role="developer", content="Functions available: check_availability."
    )
    context = LLMContext(
        [
            {"role": "developer", "content": "request task es"},
            greeting,
            tools,
            {"role": "user", "content": "Hola"},
            {"role": "developer", "content": "which-day task es"},
        ]
    )
    context.transform_messages(task.transform)  # As the user aggregator applies the frame.
    assert context.get_messages() == [
        greeting,
        tools,
        {"role": "user", "content": "Hola"},
        {"role": "developer", "content": "task en"},
    ]


async def test_a_first_turn_in_the_calls_language_only_locks_the_speech_to_text() -> None:
    switches = _Switches()
    await run_test(
        switches.lock(),
        frames_to_send=[_final("Quiero un corte", Language.ES)],
        expected_down_frames=[TranscriptionFrame],
        expected_up_frames=[STTUpdateSettingsFrame],
    )
    assert switches.locked == ["es"]
    assert switches.told == []  # The model, its task and the voice stay as they are.


async def test_interim_transcripts_and_other_frames_pass_untouched() -> None:
    switches = _Switches()
    interim = InterimTranscriptionFrame("I'd", "caller", "2026-11-20T10:00:00", Language.EN)
    passed: list[Frame] = [interim]
    down, up = await run_test(
        switches.lock(), frames_to_send=passed, expected_down_frames=[InterimTranscriptionFrame]
    )
    assert down == passed and list(up) == []
    assert switches.locked == []


async def test_a_transcript_without_a_language_is_reported_and_keeps_the_locale() -> None:
    switches = _Switches()
    with reported_error_codes() as codes:
        await run_test(
            switches.lock(),
            frames_to_send=[_final("mm", None), _final("Quiero un corte", Language.ES)],
            expected_down_frames=[TranscriptionFrame, TranscriptionFrame],
            expected_up_frames=[STTUpdateSettingsFrame],  # Locked on the next turn with one.
        )
    assert codes == ["CALLER_LANGUAGE_NOT_DETECTED"]
    assert switches.locked == ["es"]


def test_a_regional_code_maps_to_its_locale_and_an_unsupported_one_keeps_the_current() -> None:
    assert caller_locale(Language.EN_US, SUPPORTED, "es") == "en"
    assert caller_locale(Language.ES_419, SUPPORTED, "en") == "es"
    assert caller_locale(Language.EN, SUPPORTED, "es") == "en"
    assert caller_locale(Language.FR, SUPPORTED, "es") == "es"


async def _heard(*turns: tuple[str, Language | None]) -> tuple[_Switches, list[str]]:
    """A Spanish-starting call that hears `turns`: what it was asked to switch, and the codes."""
    switches = _Switches()
    with reported_error_codes() as codes:
        await run_test(switches.lock(), frames_to_send=[_final(*turn) for turn in turns])
    return switches, codes


SPANISH_TURN = ("Quiero un corte", Language.ES)
ENGLISH_TURN = ("I need a haircut", Language.EN_US)


@pytest.mark.parametrize(
    ("first", "other", "moved"),
    [(SPANISH_TURN, ENGLISH_TURN, ["es", "en"]), (ENGLISH_TURN, SPANISH_TURN, ["en", "es"])],
    ids=["from-spanish", "from-english"],
)
async def test_two_turns_in_a_row_in_the_other_language_move_a_locked_call(
    first: tuple[str, Language], other: tuple[str, Language], moved: list[str]
) -> None:
    once, codes = await _heard(first, other)
    assert once.locked == moved[:1] and codes == []
    twice, codes = await _heard(first, other, other)
    assert twice.locked == moved and twice.told[-1] == moved[-1]
    assert codes == ["CALL_LANGUAGE_CHANGED"]


async def test_the_correction_switches_the_call_before_the_second_turn_goes_on() -> None:
    second = _final(*ENGLISH_TURN)
    down, up = await run_test(
        _Switches().lock(),
        frames_to_send=[_final(*SPANISH_TURN), _final(*ENGLISH_TURN), second],
        expected_down_frames=[
            TranscriptionFrame,
            TranscriptionFrame,
            LLMUpdateSettingsFrame,
            LLMMessagesTransformFrame,
            TTSUpdateSettingsFrame,
            TranscriptionFrame,
        ],
        expected_up_frames=[STTUpdateSettingsFrame, STTUpdateSettingsFrame],
    )
    assert down[-1] is second
    hints = up[-1]
    assert isinstance(hints, STTUpdateSettingsFrame)
    assert isinstance(hints.delta, STTSettings) and hints.delta.language == "en"


async def test_a_turn_in_the_calls_language_starts_the_count_over() -> None:
    switches, _ = await _heard(SPANISH_TURN, ENGLISH_TURN, SPANISH_TURN, ENGLISH_TURN)
    assert switches.locked == ["es"] and switches.told == []


async def test_a_turn_under_three_words_neither_counts_nor_starts_over() -> None:
    switches, _ = await _heard(
        SPANISH_TURN, ("that's right", Language.EN), ("Ana Example", Language.EN)
    )
    assert switches.locked == ["es"]
    switches, _ = await _heard(
        SPANISH_TURN, ENGLISH_TURN, ("sí, claro", Language.ES), ("yes please", Language.EN),
        ENGLISH_TURN,
    )  # fmt: skip
    assert switches.locked == ["es", "en"]


@pytest.mark.parametrize("language", [None, Language.FR], ids=["undetected", "unsupported"])
async def test_a_turn_without_a_supported_language_neither_counts_nor_moves(
    language: Language | None,
) -> None:
    unknown = ("mm and so on then", language)
    switches, codes = await _heard(SPANISH_TURN, unknown, unknown)
    assert switches.locked == ["es"] and codes == []
    switches, _ = await _heard(SPANISH_TURN, ENGLISH_TURN, unknown, ENGLISH_TURN)
    assert switches.locked == ["es", "en"]


async def test_a_corrected_call_can_be_corrected_again_by_the_same_rule() -> None:
    switches, codes = await _heard(
        SPANISH_TURN, ENGLISH_TURN, ENGLISH_TURN, SPANISH_TURN, SPANISH_TURN
    )
    assert switches.locked == ["es", "en", "es"]
    assert codes == ["CALL_LANGUAGE_CHANGED"] * 2


@pytest.mark.parametrize(
    ("requested", "answer", "locked"),
    [
        ("en", LanguageAnswer.MOVED, ["es", "en"]),
        ("en-US", LanguageAnswer.MOVED, ["es", "en"]),
        ("English", LanguageAnswer.MOVED, ["es", "en"]),
        ("es", LanguageAnswer.SAME, ["es"]),
        ("fr", LanguageAnswer.UNSUPPORTED, ["es"]),
        ("klingon", LanguageAnswer.UNSUPPORTED, ["es"]),
    ],
)
async def test_a_language_asked_for_moves_a_locked_call_at_once(
    requested: str, answer: LanguageAnswer, locked: list[str]
) -> None:
    switches = _Switches()
    lock = switches.lock()
    with reported_error_codes() as codes:
        await run_test(lock, frames_to_send=[_final(*SPANISH_TURN)])
        assert await lock.ask(requested) is answer
    assert switches.locked == locked
    assert codes == (["CALL_LANGUAGE_CHANGED"] if answer is LanguageAnswer.MOVED else [])


async def test_a_call_that_moved_on_request_is_still_corrected_by_two_turns() -> None:
    switches = _Switches()
    lock = switches.lock()
    await run_test(lock, frames_to_send=[_final(*SPANISH_TURN), _final(*ENGLISH_TURN)])
    await lock.ask("en")  # The count of the turn that asked starts over with the move.
    await run_test(lock, frames_to_send=[_final(*SPANISH_TURN)])
    assert switches.locked == ["es", "en"]
    await run_test(lock, frames_to_send=[_final(*SPANISH_TURN)])
    assert switches.locked == ["es", "en", "es"]


async def test_asking_before_the_lock_locks_the_language_asked_for() -> None:
    switches = _Switches()
    lock = switches.lock()
    await run_test(lock, frames_to_send=[_final("English.", Language.EN)])
    assert await lock.ask("en") is LanguageAnswer.MOVED
    assert switches.locked == ["en"]
