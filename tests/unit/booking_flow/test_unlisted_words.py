"""Words the content does not list lead to a question, never to the day or time the caller
replaced; what is said of something else replaces nothing (ADR 0019)."""

from datetime import date

import pytest

from tests.unit.booking_flow.test_day_correction import TUESDAY, WEDNESDAY, _Call
from voice_call_agent.booking_flow.stall_count import StallCount

_TUE, _WED = {"weekday": "martes"}, {"weekday": "miércoles"}


@pytest.mark.parametrize(
    "turn",
    [
        "el martes... uy, el miércoles",
        "el martes, mejor dicho el miércoles",
        "el martes bah el miércoles",
        "el martes, en realidad el miércoles",
        "el martes, pensándolo bien el miércoles",
        "el martes ay no el miércoles",
        "Tuesday, on second thought Wednesday",
        "Tuesday hmm Wednesday",
        "Tuesday, or better Wednesday",
        "Tuesday, let's say Wednesday",
        "Tuesday scratch it Wednesday",
    ],
)
def test_a_day_replaced_in_other_words_is_asked_about(turn: str) -> None:
    assert not isinstance(_Call(turn).asks(**_TUE), date)


@pytest.mark.parametrize(
    "after",
    [
        "no me conviene",
        "no me queda",
        "tampoco",
        "no me cuadra",
        "no puede ser",
        "isn't possible",
        "won't do",
        "is not great",
        "doesn't suit me",
        "can't happen",
    ],
)
def test_what_is_ruled_out_after_it_is_not_taken(after: str) -> None:
    day = "el martes" if after[:2] in ("no", "ta") else "Tuesday"
    assert not isinstance(_Call(f"{day} {after}").asks(**_TUE), date)


@pytest.mark.parametrize(
    "later",
    [
        "mi número es 4 1 4",
        "tengo 2 gatos",
        "mis 2 hijos vienen",
        "my number is 4 1 4",
        "our 3 dogs say hi",
        "we have 2 cars",
        "mi cumpleaños es el 3 de junio",
        "I work until Friday",
        "estoy de viaje hasta el jueves",
        "my birthday is June the 3rd",
    ],
)
def test_something_said_of_another_matter_replaces_nothing(later: str) -> None:
    assert _Call("el martes", later).asks(**_TUE) == TUESDAY


@pytest.mark.parametrize(
    "later",
    [
        "mejor el miércoles porfa",
        "Wednesday suits me",
        "miércoles, va",
        "do Wednesday",
        "miércoles",
    ],
)
def test_another_day_said_later_is_still_asked_about(later: str) -> None:
    got = _Call("el martes", later).asks(**_TUE)
    assert not isinstance(got, date)
    assert _Call("el martes", later).asks(**_WED) in (WEDNESDAY, got)


@pytest.mark.parametrize("status", ["weekday_mismatch", "week_unclear", "day_corrected"])
def test_asking_the_same_again_three_times_offers_the_way_out(status: str) -> None:
    count = StallCount()
    assert [count.tally({"status": status}) for _ in range(3)] == [False, False, True]
