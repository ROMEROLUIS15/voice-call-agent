"""A goodbye counts a voice as well as a turn, until a voice brought no words."""

from typing import cast
from unittest.mock import AsyncMock

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import FramePushed

from voice_call_agent.speech_pipeline.goodbye_hearing import GoodbyeHearing


async def _push(hearing: GoodbyeHearing, *frames: Frame) -> None:
    for frame in frames:
        await hearing.on_push_frame(cast(FramePushed, type("_Pushed", (), {"frame": frame})()))


def _hearing(words: list[str]) -> GoodbyeHearing:
    return GoodbyeHearing(words=lambda: " ".join(words), call_id="call")


async def test_a_voice_already_there_when_the_goodbye_starts_keeps_the_call_open() -> None:
    hearing, ended = _hearing([]), AsyncMock()
    await _push(hearing, VADUserStartedSpeakingFrame())
    hearing.arm(ended)
    await _push(hearing, BotStartedSpeakingFrame(), BotStoppedSpeakingFrame())
    ended.assert_not_awaited()
    assert hearing.voice_unanswered()


async def test_after_a_voice_without_words_the_next_goodbye_ignores_the_voice() -> None:
    words: list[str] = []
    hearing, ended = _hearing(words), AsyncMock()
    for _ in range(2):
        hearing.arm(ended)
        await _push(hearing, BotStartedSpeakingFrame(), VADUserStartedSpeakingFrame())
        await _push(hearing, BotStoppedSpeakingFrame(), VADUserStoppedSpeakingFrame())
    ended.assert_awaited_once()


async def test_a_turn_still_stops_the_capped_goodbye_and_words_lift_the_cap() -> None:
    words: list[str] = []
    hearing, ended = _hearing(words), AsyncMock()
    hearing.arm(ended)
    await _push(hearing, BotStartedSpeakingFrame(), VADUserStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame(), VADUserStoppedSpeakingFrame())
    hearing.arm(ended)
    await _push(hearing, BotStartedSpeakingFrame(), UserStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame(), UserStoppedSpeakingFrame())
    ended.assert_not_awaited()
    words.append("una pregunta")
    assert not hearing.voice_unanswered()
