"""Everything a day can be said with works whatever language the call is in, the caller spoke and
the model passed the name in (ADR 0021). The lists come from each locale's content, so a new
entry or a new language is covered by itself."""

from collections.abc import Iterator
from datetime import date, timedelta
from itertools import product

from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.named_day import RELATIVE_DAYS, DayQuestion
from voice_call_agent.booking_flow.requested_day import HeardDays, requested_day
from voice_call_agent.conversation_content.content_loader import (
    ConversationContent,
    load_supported_contents,
)

CONTENTS = load_supported_contents()
ALL = tuple(CONTENTS.values())
TODAY = date(2026, 10, 26)  # A Monday.


def _asked(call_in: ConversationContent, words: str, **day: object) -> object:
    call = CheckAvailabilityArguments.model_validate({"service_id": "haircut", **day})
    return requested_day(call, call_in, TODAY, HeardDays(lambda: words, ALL))


def _languages() -> Iterator[tuple[ConversationContent, ...]]:
    """The call's language, the one the caller said the day in, and the one of the name the
    model passes."""
    return product(ALL, repeat=3)


def _next(number: int, month: int | None = None) -> date:
    """The next date from today on with that day number, in that month (1 to 12) if given."""
    days = (TODAY + timedelta(days=ahead) for ahead in range(800))
    return next(d for d in days if d.day == number and month in (None, d.month))


def test_every_weekday_this_week_and_next() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, passed in _languages():
        for index in range(7):
            name = passed.booking_briefing.weekdays[index]
            words = said.booking_briefing.weekdays[index]
            coming = TODAY + timedelta(days=(index - TODAY.weekday() - 1) % 7 + 1)
            following = TODAY + timedelta(days=7 - TODAY.weekday() + index)
            if (got := _asked(call_in, words, weekday=name)) != coming:
                wrong.append((call_in.locale, words, name, got))
            late = f"{words} {said.booking_briefing.next_week[0]}"
            if (got := _asked(call_in, late, weekday=name, next_week=True)) != following:
                wrong.append((call_in.locale, words, name, "next week", got))
    assert wrong == []


def test_no_weekday_counts_for_another_in_any_language() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, passed in _languages():
        for index, other in product(range(7), repeat=2):
            words = said.booking_briefing.weekdays[other]
            name = passed.booking_briefing.weekdays[index]
            got = _asked(call_in, words, weekday=name)
            if isinstance(got, date) is not (index == other):
                wrong.append((call_in.locale, words, name, got))
    assert wrong == []


def test_every_month() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, passed in _languages():
        for index in range(12):
            words = f"15 {said.booking_briefing.months[index]}"
            name = passed.booking_briefing.months[index]
            got = _asked(call_in, words, day_number=15, month=name)
            if got != _next(15, index + 1):
                wrong.append((call_in.locale, words, name, got))
    assert wrong == []


def test_a_month_never_said_is_left_out_of_the_day_said() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, passed in _languages():
        for index in range(12):
            other = said.booking_briefing.months[(index + 1) % 12]
            weekday = said.booking_briefing.weekdays[1]
            got = _asked(
                call_in,
                f"{weekday} {other}",
                weekday=passed.booking_briefing.weekdays[1],
                month=passed.booking_briefing.months[index],
            )
            if got != TODAY + timedelta(days=1):  # The weekday alone: tomorrow.
                wrong.append((call_in.locale, other, index, got))
    assert wrong == []


def test_every_day_of_the_month_however_it_is_written() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said in product(ALL, repeat=2):
        moments = said.spoken_moments
        for number in range(1, 32):
            ways = [str(number), moments.numbers[number], moments.day_numbers[number]]
            ways += [f"{number}{suffix}" for suffix in moments.ordinal_suffixes]
            ways += [said.booking_briefing.first_of_month] if number == 1 else []
            for words in ways:
                if (got := _asked(call_in, words, day_number=number)) != _next(number):
                    wrong.append((call_in.locale, words, number, got))
    assert wrong == []


def test_every_way_of_naming_a_day_from_today() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, passed in _languages():
        for key, phrases in said.booking_briefing.relative_days.items():
            expected = TODAY + timedelta(days=RELATIVE_DAYS[key])
            for words in phrases:
                # The model passes the key, the caller's words, or the other language's.
                for given in (key, words, passed.booking_briefing.relative_days[key][0]):
                    if (got := _asked(call_in, words, relative_day=given)) != expected:
                        wrong.append((call_in.locale, words, given, got))
    assert wrong == []


def test_a_weekday_and_a_date_that_disagree_are_asked_whatever_language_each_is_in() -> None:
    wrong: list[tuple[object, ...]] = []
    for call_in, said, other in _languages():
        for index in range(7):
            # The 4th of November 2026 is a Wednesday (index 2).
            month = other.booking_briefing.months[10]
            weekday = said.booking_briefing.weekdays[index]
            got = _asked(
                call_in,
                f"{weekday} 4 {month}",
                weekday=weekday,
                day_number=4,
                month=month,
            )
            expected = date(2026, 11, 4)
            asked = isinstance(got, DayQuestion) and got.said_date == expected
            if asked is (index == expected.weekday()) or (not asked and got != expected):
                wrong.append((call_in.locale, weekday, month, got))
    assert wrong == []
