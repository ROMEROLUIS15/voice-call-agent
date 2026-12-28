"""The days one turn of the caller names, in any loaded language, and what the turn says about
each: negated, after a word of correction, or about something else (ADR 0019)."""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from voice_call_agent.booking_flow.named_day import RELATIVE_DAYS
from voice_call_agent.booking_flow.spoken_words import Word, plain, spans, words_of
from voice_call_agent.conversation_content.content_loader import ConversationContent


@dataclass(frozen=True)
class Mention:
    """One day as said; only the parts said are set."""

    start: int
    end: int
    weekday: int | None = None
    number: int | None = None
    month: int | None = None
    offset: int | None = None
    """Days from today ("mañana")."""
    next_week: bool = False
    negated: bool = False
    corrects: bool = False
    """A word of correction parts it from the day before it in the turn."""
    filler: bool = False
    incidental: bool = False
    """A limit, or said of something else ("until Friday", a birthday): it replaces nothing
    unless a word of correction parts it from the day before."""


@dataclass(frozen=True)
class Turn:
    words: list[Word]
    mentions: list[Mention]
    aside: bool
    """The turn asks for something besides, or when the business opens."""
    next_week: list[bool]
    """One entry per next-week phrase said, `True` when negated."""
    first: bool
    second: bool
    """Which of two days asked about the turn picks ("the second one")."""
    this_week: bool
    others: tuple[int, ...] = ()
    """Where the turn names another service."""


class Vocabulary:
    """The words of every loaded language that days are read with."""

    def __init__(self, spoken: Sequence[ConversationContent]) -> None:
        self.spoken = spoken
        briefings = [content.booking_briefing for content in spoken]
        self.words = {
            field: tuple(p for b in briefings for p in getattr(b.day_words, field))
            for field in type(briefings[0].day_words).model_fields
        }
        self.weekdays = {name: i for b in briefings for i, name in enumerate(b.weekdays)}
        self.months = {name: i for b in briefings for i, name in enumerate(b.months)}
        self.relative = {
            phrase: RELATIVE_DAYS[key]
            for b in briefings
            for key, said in b.relative_days.items()
            for phrase in said
        }
        self.next_week = tuple(p for b in briefings for p in b.next_week)
        self.weekdays_as_said = {_as_said(name): i for name, i in self.weekdays.items()}
        self.months_as_said = {_as_said(name): i for name, i in self.months.items()}
        self.relative_as_said = {_as_said(name): i for name, i in self.relative.items()}
        self.single = {
            field: frozenset(word for phrase in said for word in plain(phrase))
            for field, said in self.words.items()
        }
        """Each field's words one by one, for the fields that list single words."""
        self.noon_words, self.one_words = (
            frozenset(w for b in briefings for p in getattr(b.time_words, name) for w in plain(p))
            for name in ("noon", "one")
        )
        self.lead_ends = frozenset(plain(p)[-1] for b in briefings for p in b.time_words.leads)
        """A turn with no number, no noon and no one o'clock after a lead says no time."""
        self.minute_links = frozenset(
            w for b in briefings for p in (*b.time_words.past, *b.time_words.to) for w in plain(p)
        )
        self.lead_words = frozenset(
            w for b in briefings for p in b.time_words.leads for w in plain(p)
        )
        self.day_starts = frozenset(
            plain(p)[0]
            for said in (self.weekdays, self.months, self.relative, self.next_week)
            for p in said
        )
        """A turn with none of these and no number names no day."""


def _text(words: Sequence[Word], start: int, end: int) -> str:
    return " ".join(word.text for word in words[start:end])


def _as_said(phrase: str) -> str:
    return " ".join(plain(phrase))


def read_turn(
    text: str, vocabulary: Vocabulary, others: Sequence[str] = (), *, answering: bool = False
) -> Turn:
    """What `text` says about days. `others` are words of other services; `answering`, the
    turn answers a question about days, so a number alone is a day of the month."""
    words = words_of(text, vocabulary.spoken)
    said = vocabulary.words
    named = any(word.value is not None or word.text in vocabulary.day_starts for word in words)
    if not (named or answering):  # Most turns: no day, nothing else to read.
        return Turn(words, [], False, [], False, False, False)
    mentions = _mentions(words, vocabulary, answering)
    said_weeks = spans(words, vocabulary.next_week)
    weeks = [negated_before(words, start, vocabulary) for start, _ in said_weeks]
    for (start, end), negated in zip(said_weeks, weeks, strict=True):
        _place_week(mentions, start, end, negated)
    aside = spans(words, (*said["another"], *said["opening_question"]))
    mentions = [replace(m, incidental=_incidental(words, m.start, vocabulary)) for m in mentions]
    return Turn(
        words,
        sorted(mentions, key=lambda mention: mention.start),
        bool(aside),
        weeks,
        bool(spans(words, said["first_choice"])),
        bool(spans(words, said["second_choice"])),
        bool(spans(words, said["this_week"])),
        tuple(start for start, _ in spans(words, others)),
    )


def _incidental(words: list[Word], start: int, vocabulary: Vocabulary) -> bool:
    """Whether the day is a limit, or its clause is about something else."""
    at = start
    while at and words[at - 1].text in vocabulary.single["glue"]:
        at -= 1
    if any(end in (at, start) for _, end in spans(words, vocabulary.words["limits"])):
        return True
    first = max((i for i in range(start + 1) if words[i].after_break), default=0)
    return any(first <= at < start for at, _ in spans(words, vocabulary.words["other_matters"]))


def _mentions(words: list[Word], vocabulary: Vocabulary, answering: bool) -> list[Mention]:
    parts = [
        Mention(start, end, weekday=vocabulary.weekdays_as_said[_text(words, start, end)])
        for start, end in spans(words, vocabulary.weekdays)
    ]
    parts += [
        Mention(start, end, month=vocabulary.months_as_said[_text(words, start, end)])
        for start, end in spans(words, vocabulary.months)
    ]
    fillers = {tuple(span) for span in spans(words, vocabulary.words["filler_days"])}
    before = vocabulary.single["not_a_day_after"]
    for start, end in spans(words, vocabulary.relative):
        if start and words[start - 1].text in before:
            continue
        offset = vocabulary.relative_as_said[_text(words, start, end)]
        parts.append(Mention(start, end, offset=offset, filler=(start, end) in fillers))
    parts += _numbers(words, parts, vocabulary, answering)
    return _joined(words, sorted(parts, key=lambda part: part.start), vocabulary)


def _numbers(
    words: list[Word], parts: list[Mention], vocabulary: Vocabulary, answering: bool
) -> list[Mention]:
    """The numbers that are a day of the month: next to a weekday or month, after a word that
    makes it a date, or alone in an answer; never a time, a quantity or a choice."""
    said = vocabulary.words
    months = {p.start for p in parts if p.month is not None}
    after_months = {p.end for p in parts if p.month is not None}
    weekday_ends = {p.end for p in parts if p.weekday is not None}
    choices = spans(words, (*said["first_choice"], *said["second_choice"]))
    followers = {start for start, _ in spans(words, said["not_a_date_before"])}
    times = [content.booking_briefing.time_words for content in vocabulary.spoken]
    leaders = {end for _, end in spans(words, [lead for one in times for lead in one.leads])}
    dates, glue = vocabulary.single["date_words"], vocabulary.single["glue"]
    found = []
    for at, word in enumerate(words):
        if word.value is None or not 1 <= word.value <= 31:
            continue
        back = at
        while back and words[back - 1].text in glue:
            back -= 1
        ahead = at + 1
        while ahead < len(words) and words[ahead].text in glue:
            ahead += 1
        of_a_month = ahead in months or back in after_months or at in after_months
        if not of_a_month and _beside_a_number(words, at):
            continue
        chosen = any(start <= at < end for start, end in choices)
        if not of_a_month:
            if at + 1 in followers or at in leaders or chosen:
                continue
            dated = at and words[at - 1].text in dates
            if not (answering or dated or back in weekday_ends or (word.ordinal and back < at)):
                continue
        found.append(Mention(at, at + 1, number=word.value))
    return found


def _beside_a_number(words: list[Word], at: int) -> bool:
    """Digits read one after another ("4 14"), not a day."""
    beside = [j for j in (at - 1, at + 1) if 0 <= j < len(words)]
    return any(words[j].value is not None and not words[max(at, j)].after_break for j in beside)


def _joined(words: list[Word], parts: list[Mention], vocabulary: Vocabulary) -> list[Mention]:
    """Parts side by side are one day ("martes 3 de noviembre"), marked as negated or
    corrected; a month alone names none."""
    glue = vocabulary.single["glue"]
    days: list[Mention] = []
    for part in parts:
        last = days[-1] if days else None
        fields = ("weekday", "number", "month", "offset")
        if (
            last
            and not ruled_out_after(words, part.end, vocabulary)
            and all(word.text in glue for word in words[last.end : part.start])
            and not any(getattr(last, f) is not None is not getattr(part, f) for f in fields)
        ):
            days[-1] = replace(
                last,
                end=part.end,
                weekday=last.weekday if part.weekday is None else part.weekday,
                number=last.number if part.number is None else part.number,
                month=last.month if part.month is None else part.month,
                offset=last.offset if part.offset is None else part.offset,
            )
        else:
            days.append(part)
    days = [d for d in days if (d.weekday, d.number, d.offset) != (None, None, None)]
    corrections = [start for start, _ in spans(words, vocabulary.words["correction"])]
    marked = []
    for index, day in enumerate(days):
        after = days[index + 1].start if index + 1 < len(days) else len(words)
        since = days[index - 1].end if index else 0
        corrects = any(since <= at < day.start or day.end <= at < after for at in corrections)
        negated = negated_before(words, day.start, vocabulary)
        negated = negated or ruled_out_after(words, day.end, vocabulary)
        marked.append(replace(day, negated=negated, corrects=corrects))
    return marked


def negated_before(words: list[Word], start: int, vocabulary: Vocabulary) -> bool:
    """A negation right before `start`, with no punctuation between: "no el martes", not
    "no, el martes"."""
    glue = vocabulary.single["glue"]
    ends = {end for _, end in spans(words, vocabulary.words["negation"])}
    at = start
    while at and not words[at].after_break:
        if at in ends:
            return True
        if words[at - 1].text not in glue:
            return False
        at -= 1
    return False


def ruled_out_after(words: list[Word], end: int, vocabulary: Vocabulary) -> bool:
    """A negation that starts right after the day or time, in the same clause: "el martes no
    me sirve", "Tuesday doesn't work"."""
    starts = {start for start, _ in spans(words, vocabulary.words["negation_after"])}
    at = end
    while at < len(words) and not words[at].after_break:
        if at in starts:
            return True
        if words[at].text not in vocabulary.single["glue"]:
            return False
        at += 1
    return False


def set_apart(words: list[Word], end: int, vocabulary: Vocabulary) -> bool:
    """Whether what is said after a day or time starts its own clause, or negates at once: a
    "no" after other words may be taking the first one back ("Tuesday ay no Wednesday")."""
    if end >= len(words) or words[end].after_break:
        return True
    negations = (*vocabulary.words["negation"], *vocabulary.words["negation_after"])
    return any(start == end for start, _ in spans(words, negations))


def _place_week(mentions: list[Mention], start: int, end: int, negated: bool) -> None:
    """Next week belongs to the nearest weekday of the turn; negated, it adds the day it rules
    out."""
    weekdays = [i for i, m in enumerate(mentions) if m.weekday is not None and not m.next_week]
    if not weekdays:
        return
    near = min(weekdays, key=lambda i: max(start - mentions[i].end, mentions[i].start - end))
    if negated:
        weekday = mentions[near].weekday  # The weekday alone: a date said stays wanted.
        ruled_out = Mention(start, end, weekday=weekday, next_week=True, negated=True)
        mentions.append(ruled_out)
    else:
        mentions[near] = replace(mentions[near], next_week=True)
