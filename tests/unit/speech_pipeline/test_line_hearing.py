"""Whether the caller heard a line of the code whole: not if they spoke over it."""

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

from voice_call_agent.speech_pipeline.line_hearing import LineHearing


async def _push(hearing: LineHearing, frame: Frame) -> None:
    await hearing.on_push_frame(cast(FramePushed, type("_Pushed", (), {"frame": frame})()))


async def test_a_read_back_spoken_over_was_not_heard_and_a_new_one_starts_clean() -> None:
    hearing = LineHearing()
    assert hearing.heard()  # No read-back yet: nothing to have missed.
    hearing.arm()
    assert not hearing.heard()  # Queued, not played yet.
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, UserStartedSpeakingFrame())  # The caller speaks over it.
    await _push(hearing, BotStoppedSpeakingFrame())
    await _push(hearing, UserStoppedSpeakingFrame())
    assert not hearing.heard()
    hearing.arm()  # Read back again.
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    await _push(hearing, UserStartedSpeakingFrame())  # The answer, after it ended.
    assert hearing.heard()


async def test_speech_over_another_line_does_not_count() -> None:
    hearing = LineHearing()
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, UserStartedSpeakingFrame())  # Over the greeting, say.
    await _push(hearing, BotStoppedSpeakingFrame())
    await _push(hearing, UserStoppedSpeakingFrame())
    hearing.arm()
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    assert hearing.heard()


async def test_a_caller_still_talking_when_it_starts_did_not_hear_it() -> None:
    hearing = LineHearing()
    await _push(hearing, UserStartedSpeakingFrame())  # Their turn goes on while it is made.
    hearing.arm()
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    assert not hearing.heard()
    await _push(hearing, UserStoppedSpeakingFrame())
    hearing.arm()  # Read back again, with the caller silent.
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    assert hearing.heard()


async def test_each_way_of_missing_a_read_back_is_named() -> None:
    hearing = LineHearing()
    assert hearing.missed() is None  # No read-back yet.
    hearing.arm()
    assert hearing.missed() == "not_played"  # Queued, never started.
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, UserStartedSpeakingFrame())
    assert hearing.missed() == "spoken_over"  # The caller spoke while it played.
    await _push(hearing, BotStoppedSpeakingFrame())
    hearing.arm()  # Read back again while the caller is still speaking.
    await _push(hearing, BotStartedSpeakingFrame())
    assert hearing.missed() == "caller_was_speaking"  # Over it from its first word.
    await _push(hearing, UserStoppedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    hearing.arm()
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    assert hearing.missed() is None and hearing.heard()


async def test_what_follows_a_line_runs_once_it_was_heard_whole() -> None:
    hearing, heard = LineHearing(), AsyncMock()
    hearing.arm(heard)
    await _push(hearing, BotStartedSpeakingFrame())
    heard.assert_not_awaited()
    await _push(hearing, BotStoppedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())  # Observers see a frame at every hop.
    heard.assert_awaited_once()


async def test_a_line_queued_behind_another_ends_with_it() -> None:
    hearing, heard = LineHearing(), AsyncMock()
    await _push(hearing, BotStartedSpeakingFrame())
    hearing.arm(heard)
    await _push(hearing, BotStoppedSpeakingFrame())
    heard.assert_awaited_once()


async def test_nothing_follows_a_line_spoken_over_or_dropped_before_it_started() -> None:
    hearing, heard = LineHearing(), AsyncMock()
    hearing.arm(heard)
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, UserStartedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    await _push(hearing, UserStoppedSpeakingFrame())
    hearing.arm(heard)
    await _push(hearing, UserStartedSpeakingFrame())  # The interruption drops the queued line.
    await _push(hearing, UserStoppedSpeakingFrame())
    await _push(hearing, BotStartedSpeakingFrame())  # The reply to what they said.
    await _push(hearing, BotStoppedSpeakingFrame())
    heard.assert_not_awaited()


async def test_a_voice_without_a_turn_does_not_count_against_a_read_back() -> None:
    hearing = LineHearing()
    hearing.arm()
    await _push(hearing, BotStartedSpeakingFrame())
    await _push(hearing, VADUserStartedSpeakingFrame())  # A cough.
    await _push(hearing, VADUserStoppedSpeakingFrame())
    await _push(hearing, BotStoppedSpeakingFrame())
    assert hearing.heard()  # Reading it again would block the booking.


async def test_a_read_back_heard_before_the_language_changed_does_not_count() -> None:
    hearing = LineHearing()
    hearing.language_changed()
    assert hearing.missed() == "other_language"
    hearing.arm()  # Read back again, in the new language.
    assert hearing.missed() == "not_played"
