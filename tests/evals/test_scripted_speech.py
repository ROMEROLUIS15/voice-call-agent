"""The scripted speech-to-text says each caller turn as Flux does, with the language it detects."""

import pytest
from pipecat.frames.frames import Frame, TranscriptionFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.transcriptions.language import Language

from evals.conversation_harness import scripted_speech
from evals.conversation_harness.scripted_speech import ScriptedSpeechToText


@pytest.mark.parametrize("language", [Language.ES, Language.EN])
async def test_each_final_transcript_carries_the_callers_language(
    language: Language, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The language lock reads it from the caller's first final transcript (ADR 0021)."""
    monkeypatch.setattr(scripted_speech, "CALLER_MS_PER_WORD", 0)
    stt = ScriptedSpeechToText(language)
    pushed: list[Frame] = []

    async def keep(frame: Frame, _direction: FrameDirection = FrameDirection.DOWNSTREAM) -> None:
        pushed.append(frame)

    async def ignore(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(stt, "push_frame", keep)
    monkeypatch.setattr(stt, "broadcast_frame", ignore)
    await stt.caller_says("Hi there")
    [transcript] = [frame for frame in pushed if isinstance(frame, TranscriptionFrame)]
    assert (transcript.text, transcript.language, transcript.finalized) == (
        "Hi there",
        language,
        True,
    )
