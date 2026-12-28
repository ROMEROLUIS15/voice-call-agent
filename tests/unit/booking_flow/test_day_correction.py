"""The caller's latest words about a day win: a day they replaced is asked about, never taken,
and nothing is asked when there is nothing to correct (ADR 0019). Days and correction words come
from each locale's content."""

from datetime import date
from itertools import product

from tests.browser_peer import reported_error_codes
from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import DayQuestion
from voice_call_agent.booking_flow.requested_day import HeardDays, requested_day
from voice_call_agent.booking_flow.step_outcomes import StepOutcome
from voice_call_agent.conversation_content.content_loader import (
    ConversationContent,
    load_supported_contents,
)

CONTENTS = load_supported_contents()
ALL = tuple(CONTENTS.values())
ES, EN = CONTENTS["es"], CONTENTS["en"]
TODAY = date(2026, 10, 26)  # A Monday.
TUESDAY, WEDNESDAY = date(2026, 10, 27), date(2026, 10, 28)
NEXT_TUESDAY = date(2026, 11, 3)
Way = tuple[str, dict[str, object], date]
"""Words for a day, the fields the model passes for it, and its date."""


def _ways(said: ConversationContent) -> list[Way]:
    """Every way of naming a day, in one language."""
    briefing, moments = said.booking_briefing, said.spoken_moments
    english = said is EN
    number = "the thirtieth" if english else "el treinta"
    month = briefing.months[10]
    dated = f"{month} {moments.day_numbers[5]}" if english else f"el cinco de {month}"
    relative = briefing.relative_days["day_after_tomorrow"][0]
    following = f"{briefing.weekdays[3]} {briefing.next_week[0]}"
    return [
        (briefing.weekdays[1], {"weekday": briefing.weekdays[1]}, TUESDAY),
        (briefing.weekdays[4], {"weekday": briefing.weekdays[4]}, date(2026, 10, 30)),
        (number, {"day_number": 30}, date(2026, 10, 30)),
        (dated, {"day_number": 5, "month": month}, date(2026, 11, 5)),
        (relative, {"relative_day": "day_after_tomorrow"}, WEDNESDAY),
        (following, {"weekday": briefing.weekdays[3], "next_week": True}, date(2026, 11, 5)),
    ]


class _Call:
    """One call: what the caller said so far, and the days the model asks for."""

    def __init__(self, *turns: str, locale: str = "es", services: tuple[str, ...] = ()) -> None:
        self.turns = list(turns)
        self.content = CONTENTS[locale]
        self.services = services
        self.heard = HeardDays(lambda: " ".join(self.turns), ALL, turns=lambda: self.turns)

    def asks(self, **day: object) -> date | DayQuestion | StepOutcome:
        call = CheckAvailabilityArguments.model_validate({"service_id": "haircut"} | day)
        return requested_day(call, self.content, TODAY, self.heard, self.services)


def _question(got: object, old: date, new: date) -> bool:
    return isinstance(got, DayQuestion) and (got.said_date, got.weekday_date) == (old, new)


def _corrections() -> list[tuple[ConversationContent, str]]:
    return [(c, word) for c in ALL for word in c.booking_briefing.day_words.correction]


def test_a_day_replaced_in_a_later_turn_is_asked_about_whatever_names_it() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, old_in, new_in in product(CONTENTS, ALL, ALL):
        for old, new in product(_ways(old_in), _ways(new_in)):
            if old[2] == new[2]:
                continue
            turns = (old[0], f"{new_in.booking_briefing.day_words.correction[0]}, {new[0]}")
            stale = _Call(*turns, locale=call_in).asks(**old[1])
            fresh = _Call(*turns, locale=call_in).asks(**new[1])
            if not _question(stale, old[2], new[2]) or fresh != new[2]:
                wrong.append((call_in, turns, stale, fresh))
    assert wrong == []


def test_a_day_replaced_without_a_correction_word_is_asked_about_too() -> None:
    for first, second in product(ALL, ALL):
        old, new = first.booking_briefing.weekdays[1], second.booking_briefing.weekdays[2]
        call = _Call(old, new)
        assert _question(call.asks(weekday=old), TUESDAY, WEDNESDAY), (old, new)


def test_every_correction_word_inside_one_turn() -> None:
    wrong: list[tuple[object, ...]] = []
    for said, word in _corrections():
        old, new = said.booking_briefing.weekdays[1], said.booking_briefing.weekdays[2]
        turn = f"{old}... {word}, {new}"
        with reported_error_codes() as codes:
            stale = _Call(turn).asks(weekday=old)
        if not _question(stale, TUESDAY, WEDNESDAY) or codes != ["DAY_CORRECTED"]:
            wrong.append((turn, stale, codes))
        if (fresh := _Call(turn).asks(weekday=new)) != WEDNESDAY:
            wrong.append((turn, fresh))
    assert wrong == []


def test_a_negated_day_does_not_count() -> None:
    for turn, locale in [
        ("el miércoles en vez del martes", "es"),
        ("Wednesday instead of Tuesday", "en"),
        ("Wednesday, not Tuesday", "en"),
    ]:
        first, second = turn.split()[1 if locale == "es" else 0], turn.split()[-1]
        call = _Call(turn, locale=locale)
        assert _question(call.asks(weekday=second), TUESDAY, WEDNESDAY), turn
        assert _Call(turn, locale=locale).asks(weekday=first) == WEDNESDAY, turn


def test_a_day_only_negated_is_asked_for_again() -> None:
    call = _Call("el martes", "el martes no puedo, no el martes")
    assert isinstance(call.asks(weekday="martes"), StepOutcome)


def test_two_services_on_two_days_are_not_a_correction() -> None:
    services = ("barba", "shave")
    for turns in [
        ("un corte el martes y la barba el miércoles",),
        ("a haircut on Tuesday and a shave on Wednesday",),
        ("el martes", "y también el miércoles para otra cosa"),
        ("Tuesday", "a shave on Wednesday"),
        ("el martes", "la barba el miércoles"),
        ("Tuesday", "and another appointment on Wednesday"),
    ]:
        call = _Call(*turns, services=services)
        assert call.asks(weekday="martes") == TUESDAY, turns
        assert call.asks(weekday="miércoles") == WEDNESDAY, turns


def test_nothing_is_asked_when_there_is_nothing_to_correct() -> None:
    for turns in [
        ("el martes", "Tuesday, yes"),
        ("Tuesday", "el martes"),
        ("el martes", "¿abren el domingo?", "el corte entonces"),
        ("Tuesday", "are you open on Sunday?", "the haircut then"),
        ("el martes", "a las tres de la tarde"),
        ("el martes", "a las diez de la mañana"),
        ("Tuesday", "at three, for one person"),
        ("el martes", "somos tres, a las 4"),
        ("el martes", "el mismo día está bien"),
        ("Tuesday", "the same day, the first one you have"),
        ("Tuesday", "the second one"),
        ("el martes", "ahorita le digo el nombre"),
        ("el martes 27 de octubre", "sí, el 27"),
        ("el martes", "no, a las cuatro"),
        ("el martes", "no, gracias"),
        ("Tuesday", "tomorrow"),  # The same day said another way.
    ]:
        assert _Call(*turns).asks(weekday="martes") == TUESDAY, turns


def test_the_same_day_passed_again_after_the_code_said_it() -> None:
    call = _Call("el martes")
    assert call.asks(weekday="martes") == TUESDAY
    call.turns.append("la barba también, el mismo día")
    assert call.asks(weekday="martes") == TUESDAY
    call.turns.append("mejor el miércoles")
    assert _question(call.asks(weekday="martes"), TUESDAY, WEDNESDAY)


def _corrected() -> _Call:
    call = _Call("el martes", "no, mejor el miércoles")
    assert _question(call.asks(weekday="martes"), TUESDAY, WEDNESDAY)
    return call


def test_the_answer_names_the_day_whatever_the_model_passes() -> None:
    answers: list[tuple[str, date]] = []
    for said in ALL:
        words = said.booking_briefing.day_words
        answers += [(phrase, TUESDAY) for phrase in words.first_choice]
        answers += [(phrase, WEDNESDAY) for phrase in words.second_choice]
        answers += [(said.booking_briefing.weekdays[1], TUESDAY)]
        answers += [(said.booking_briefing.weekdays[2], WEDNESDAY)]
    answers += [("el 28", WEDNESDAY), ("the twenty-seventh", TUESDAY), ("28", WEDNESDAY)]
    answers += [("no el martes", WEDNESDAY), ("not Wednesday", TUESDAY)]
    wrong: list[tuple[object, ...]] = []
    for (answer, expected), passed in product(answers, ["martes", "miércoles"]):
        call = _corrected()
        call.turns.append(answer)
        if (got := call.asks(weekday=passed)) != expected:
            wrong.append((answer, passed, got))
    assert wrong == []


def test_an_answer_that_names_neither_leaves_the_question() -> None:
    for answer in ["sí", "yes", "how much is it?", "a las tres", "el martes o el miércoles"]:
        call = _corrected()
        call.turns.append(answer)
        for passed in ["martes", "miércoles"]:
            assert _question(call.asks(weekday=passed), TUESDAY, WEDNESDAY), answer
    call = _corrected()
    assert _question(call.asks(weekday="miércoles"), TUESDAY, WEDNESDAY)  # Not answered yet.


def test_an_answer_with_a_third_day_is_that_day() -> None:
    call = _corrected()
    call.turns.append("mejor el viernes")
    assert call.asks(weekday="viernes") == date(2026, 10, 30)


def test_the_answer_to_which_week_is_taken_from_the_callers_words() -> None:
    answers: list[tuple[str, date]] = []
    for said in ALL:
        words = said.booking_briefing.day_words
        answers += [(phrase, TUESDAY) for phrase in words.this_week + words.first_choice]
        answers += [(phrase, NEXT_TUESDAY) for phrase in words.second_choice]
        answers += [(phrase, NEXT_TUESDAY) for phrase in said.booking_briefing.next_week]
    answers += [("not next week", TUESDAY), ("no la próxima semana", TUESDAY)]
    wrong: list[tuple[object, ...]] = []
    for (answer, expected), flag in product(answers, [True, False]):
        call = _Call("Tuesday")
        assert isinstance(call.asks(weekday="Tuesday", next_week=True), DayQuestion)
        call.turns.append(answer)
        if (got := call.asks(weekday="Tuesday", next_week=flag)) != expected:
            wrong.append((answer, flag, got))
    assert wrong == []


def test_a_negated_next_week_phrase_is_not_the_phrase() -> None:
    for turn in ["Tuesday, not next week", "el martes, no la próxima semana"]:
        assert _Call(turn).asks(weekday="martes") == TUESDAY, turn
        assert isinstance(_Call(turn).asks(weekday="martes", next_week=True), DayQuestion)


def test_next_week_supports_only_the_day_it_was_said_for() -> None:
    call = _Call("Monday next week for the haircut", "and also Tuesday")
    got = call.asks(weekday="Tuesday", next_week=True)
    assert isinstance(got, DayQuestion) and got.reason == "week_unclear"


def test_next_week_said_after_the_day_replaces_this_weeks() -> None:
    call = _Call("el martes", "el de la semana que viene")
    got = call.asks(weekday="martes")
    assert _question(got, TUESDAY, NEXT_TUESDAY)


def test_a_possessive_or_the_next_one_answers_which_week() -> None:
    for answer, expected in [
        ("this week's", TUESDAY),
        ("next week's", NEXT_TUESDAY),
        ("la siguiente", NEXT_TUESDAY),
        ("the next one", NEXT_TUESDAY),
    ]:
        call = _Call("Tuesday")
        assert isinstance(call.asks(weekday="Tuesday", next_week=True), DayQuestion)
        call.turns.append(answer)
        assert call.asks(weekday="Tuesday") == expected, answer


def test_a_correction_is_seen_in_a_turn_that_also_names_another_service() -> None:
    call = _Call("a haircut on Tuesday, no, Wednesday, and also a shave", services=("shave",))
    assert _question(call.asks(weekday="Tuesday"), TUESDAY, WEDNESDAY)


def test_another_request_of_the_same_turn_does_not_close_the_question() -> None:
    call = _Call("el martes, no, mejor el miércoles, y la barba el viernes", services=("barba",))
    assert _question(call.asks(weekday="martes"), TUESDAY, WEDNESDAY)
    assert call.asks(service_id="beard", weekday="viernes") == date(2026, 10, 30)
    call.turns.append("el primero")
    assert call.asks(weekday="miércoles") == TUESDAY
