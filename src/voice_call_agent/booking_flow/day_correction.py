"""Whether the day the model passes is the one the caller's latest words leave, and which day
an answer to the code's question names (ADR 0019)."""

from collections.abc import Sequence
from datetime import date, timedelta

from voice_call_agent.booking_flow.day_mentions import (
    Mention,
    Turn,
    Vocabulary,
    read_turn,
    set_apart,
)
from voice_call_agent.booking_flow.named_day import (
    DayQuestion,
    NamedDay,
    UnknownNamedDayError,
    day_said,
)


class Retracted:
    """The caller ruled the day out and named no other."""


class AnotherDay:
    """The answer names a day that was not asked about."""


def matches(said: Mention, day: date, today: date) -> bool:
    """Whether the words can mean that day: a weekday alone means any date with it."""
    if said.offset is not None:
        return day == today + timedelta(days=said.offset)
    if said.number is not None:
        return day.day == said.number and said.month in (None, day.month - 1)
    following = today + timedelta(days=7 - today.weekday() + day.weekday())
    return day.weekday() == said.weekday and (not said.next_week or day == following)


def date_of(said: Mention, today: date, vocabulary: Vocabulary) -> date | None:
    """The date the words name, `None` when there is no such date."""
    if said.offset is not None:
        return today + timedelta(days=said.offset)
    briefing = vocabulary.spoken[0].booking_briefing
    month = None if said.month is None else briefing.months[said.month]
    weekday = None if said.weekday is None else briefing.weekdays[said.weekday]
    try:
        return day_said(
            NamedDay(weekday, said.number, month),
            None,
            said.next_week,
            weekdays=briefing.weekdays,
            months=briefing.months,
            today=today,
        )
    except UnknownNamedDayError:  # not an error: words that name no real date
        return None


def turns_read(texts: Sequence[str], vocabulary: Vocabulary, others: Sequence[str]) -> list[Turn]:
    """Every turn read; next week said without a day is said of the weekday named before."""
    turns: list[Turn] = []
    weekday: Mention | None = None
    for text in texts:
        turn = read_turn(text, vocabulary, others)
        if weekday is not None and turn.next_week and not any(m.weekday for m in turn.mentions):
            later = Mention(0, 0, weekday=weekday.weekday, next_week=True)
            turn.mentions.append(Mention(**{**vars(later), "negated": turn.next_week[-1]}))
        named = [m for m in turn.mentions if m.weekday is not None and not m.negated]
        weekday = named[-1] if named else weekday
        turns.append(turn)
    return turns


def next_week_said(turns: Sequence[Turn], day: date, today: date) -> bool:
    """Whether the caller said next week of that day."""
    said = (m for turn in turns for m in turn.mentions if m.next_week and not m.negated)
    return any(matches(m, day, today) for m in said)


def replaced_by(
    day: date, turns: Sequence[Turn], today: date, vocabulary: Vocabulary, *, said: bool
) -> date | Retracted | None:
    """The day the caller's later words put in the place of `day`, `Retracted` when they only
    rule it out, `None` when nothing replaces it. `said`: the code already said `day`."""
    every = [(index, m) for index, turn in enumerate(turns) for m in turn.mentions]
    support = [i for i, (_, m) in enumerate(every) if not m.negated and matches(m, day, today)]
    if support:
        later, turn_of_day = every[support[-1] + 1 :], every[support[-1]][0]
    else:  # A day the code said needs no words: only the latest turn can take it back.
        later = [pair for pair in every if not said or pair[0] == len(turns) - 1]
        turn_of_day = -1
    found: date | Retracted | None = None
    said_up_to = every[support[-1]][1].end if support else 0
    for index, mention in later:
        taken_back = (
            mention.negated
            and index == turn_of_day
            and not matches(mention, day, today)
            and not set_apart(turns[index].words, said_up_to, vocabulary)
        )
        if mention.negated and not taken_back:
            if matches(mention, day, today) and found is None:
                # Not next week's: this week's takes its place.
                found = day - timedelta(days=7) if mention.next_week else Retracted()
            continue
        # In the same turn, another service counts only when named after the day.
        since = said_up_to if index == turn_of_day else 0
        elsewhere = any(at >= since for at in turns[index].others)
        aside = turns[index].aside or elsewhere or mention.incidental
        if mention.filler or (aside and not mention.corrects) or matches(mention, day, today):
            continue
        found = date_of(mention, today, vocabulary) or found
    return found


def answered(
    question: DayQuestion, texts: Sequence[str], today: date, vocabulary: Vocabulary
) -> date | AnotherDay | None:
    """The day of the question the latest words name, `None` while they name neither or both."""
    two = (question.said_date, question.weekday_date)
    for text in reversed(texts):
        turn = read_turn(text, vocabulary, answering=True)
        picks = {two[0]} if turn.first else set()
        picks |= {two[1]} if turn.second else set()
        if question.reason == "week_unclear":
            picks |= {min(two)} if turn.this_week else set()
            picks |= {min(two) if negated else max(two) for negated in turn.next_week}
        another = False
        for mention in turn.mentions:
            hits = [day for day in two if matches(mention, day, today)]
            if len(hits) == 1:
                picks.add(two[1 - two.index(hits[0])] if mention.negated else hits[0])
            another = another or not (hits or mention.negated)
        if picks:
            return picks.pop() if len(picks) == 1 else None
        if another:
            return AnotherDay()
    return None
