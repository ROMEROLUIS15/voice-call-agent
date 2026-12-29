"""Words the content does not list lead to a question, never to the day or time the caller
replaced; what is said of something else replaces nothing (ADR 0019)."""

from datetime import date, time

import pytest

from tests.practice_catalogs import TWO_BUSINESSES
from tests.unit.booking_flow.test_day_correction import TUESDAY, WEDNESDAY, _Call
from tests.unit.booking_flow.test_said_time import _heard
from voice_call_agent.booking_flow.booking_state import TimeChoice
from voice_call_agent.booking_flow.stall_count import StallCount
from voice_call_agent.booking_flow.time_check import HeardTimes
from voice_call_agent.conversation_content.content_loader import load_supported_contents

ALL = tuple(load_supported_contents().values())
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
    "turn",
    [
        "a las tres, uy, a las cuatro",
        "a las tres bah a las cuatro",
        "a las tres, mejor dicho a las cuatro",
        "a las tres, pensándolo bien a las cuatro",
        "a las tres ay no a las cuatro",
        "at three, on second thought four",
        "three, let's say four",
        "at three, make that four",
        "three hmm four",
        "at three, or better at four",
    ],
)
def test_a_time_replaced_in_other_words_is_not_used(turn: str) -> None:
    assert _heard(time(15), turn) is None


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
    day, hour = (
        ("el martes", "a las tres") if after[:2] in ("no", "ta") else ("Tuesday", "at three")
    )
    assert not isinstance(_Call(f"{day} {after}").asks(**_TUE), date)
    assert _heard(time(15), f"{hour} {after}") is None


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
    assert _heard(time(15), "a las tres", later) == time(15)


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


@pytest.mark.parametrize(
    "later", ["cuatro porfa", "four suits me", "make it 4 instead", "4 va", "mejor 4"]
)
def test_another_time_said_later_is_not_ignored(later: str) -> None:
    assert _heard(time(15), "a las tres", later) is None


@pytest.mark.parametrize(
    ("said", "at"),
    [
        ("una y cuarto", time(13, 15)),
        ("18 horas", time(18)),
        ("eleven forty", time(11, 40)),
        ("nine fifty", time(9, 50)),
        ("a quarter of five", time(16, 45)),
        ("diez y veinticinco", time(10, 25)),
    ],
)
def test_more_ways_of_saying_a_time(said: str, at: time) -> None:
    assert _heard(at, said) == at


@pytest.mark.parametrize(
    ("said", "hour"),
    [("a las dos", 2), ("a las cuatro", 4), ("at two", 2), ("four o'clock", 4), ("a las 5", 5)],
)
def test_the_half_of_the_day_the_business_is_open_is_the_one_meant(said: str, hour: int) -> None:
    assert _heard(time(hour), said) == time(hour + 12)


def _choose(starts: list[time], answer: str, passed: time = time(16)) -> time | None:
    turns = ("quiero un corte", answer)
    service = TWO_BUSINESSES.business("barbershop").services[0]
    choice = TimeChoice(service, TUESDAY, starts, None, 1, None)
    return HeardTimes(lambda: " ".join(turns), lambda: turns, ALL).chosen(passed, choice, (), ())


@pytest.mark.parametrize(
    "answer",
    [
        "sí, claro, por favor",
        "yes, that's fine thanks",
        "ok, dale",
        "perfect, thank you",
        "sí, está bien, a nombre de Ana",
        "bueno, listo",
        "yes, book it",
        "works for me",
        "I'll take it",
        "go ahead please",
        "sí, por favor, resérvalo",
        "está perfecto",
        "correcto",
    ],
)
def test_a_yes_takes_the_only_time_offered_and_never_one_of_several(answer: str) -> None:
    assert _choose([time(11)], answer) == time(11)
    assert _choose([time(11), time(12)], answer) is None


@pytest.mark.parametrize(
    "answer",
    [
        "sí, pero otro día",
        "sí, pero más tarde",
        "yes, but later",
        "yes, the later one",
        "ok, what else is there?",
        "no, gracias",
        "bueno, déjame pensar",
        "sure, if nothing earlier exists",
    ],
)
def test_a_yes_with_something_more_takes_nothing(answer: str) -> None:
    assert _choose([time(11)], answer) is None


@pytest.mark.parametrize(
    ("answer", "at"),
    [
        ("dame la de la tarde", time(15, 30)),
        ("I'll take the afternoon one", time(15, 30)),
        ("quiero la de la mañana", time(10)),
        ("the morning, please", time(10)),
        ("pongamos la de las tres", time(15, 30)),
        ("give me the three", time(15, 30)),
        ("vamos con la más tarde", time(15, 30)),
        ("I'd go for the later one", time(15, 30)),
    ],
)
def test_one_of_the_offered_times_is_told_without_saying_it_whole(answer: str, at: time) -> None:
    assert _choose([time(10), time(15, 30)], answer) == at


@pytest.mark.parametrize(
    "turn",
    ["quiero 2 citas", "I need two appointments", "un corte para dos personas", "for two people"],
)
def test_a_count_is_not_a_time(turn: str) -> None:
    assert _heard(time(14), turn) is None


@pytest.mark.parametrize("later", ["¿cuesta 20 dólares?", "is it 20 dollars?"])
def test_a_price_does_not_replace_the_time(later: str) -> None:
    assert _heard(time(17), "a las cinco", later) == time(17)


@pytest.mark.parametrize("answer", ["la del medio", "the middle one", "quiero la de en medio"])
def test_the_middle_of_three(answer: str) -> None:
    assert _choose([time(10), time(11), time(15)], answer) == time(11)


@pytest.mark.parametrize(
    "status", ["time_not_said", "weekday_mismatch", "week_unclear", "day_corrected"]
)
def test_asking_the_same_again_three_times_offers_the_way_out(status: str) -> None:
    count = StallCount()
    assert [count.tally({"status": status}) for _ in range(3)] == [False, False, True]
