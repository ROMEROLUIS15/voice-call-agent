"""Whether the caller said the day the model passes (ADR 0019).

The model passes the caller's words for the day and the code works the date out; a model that
writes the caller's next turn into its own reply ("userEl martes") would pass words the caller
never said. Each day field is looked up in what the caller said in the call: a field they did not
say is left out of a day they did say (a weekday the model worked out for a date said), and when
they said none, the code asks for the day instead of checking one. A month passed with a day
number the caller said is kept ("el 26 del mes que viene"), and a day the code already worked out
from the caller's words and said is accepted as it is (`requested_day`). A day may be named in
any loaded language, whatever the call's: the same weekday, month, day number or day from today
said in another one counts.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence

from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.step_outcomes import Step, StepOutcome
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.observability.error_reporting import report_error
from voice_call_agent.observability.error_taxonomy import ErrorCode

_DAY_FIELDS = ("relative_day", "weekday", "day_number", "month")


def said_day(
    call: CheckAvailabilityArguments,
    caller_words: str,
    content: ConversationContent,
    also_in: Sequence[ConversationContent] = (),
) -> CheckAvailabilityArguments | StepOutcome:
    """The arguments with only the day fields the caller said, or the outcome that asks for the
    day when they said none of those passed. `content` is the call's language, `also_in` the
    other ones the day may have been said in."""
    given = [field for field in _DAY_FIELDS if getattr(call, field) is not None]
    heard = f" {plain_words(caller_words)} "
    spoken = (content, *also_in)
    unsaid = [field for field in given if not _said(call, field, heard, spoken)]
    if "day_number" in given and "day_number" not in unsaid and "month" in unsaid:
        unsaid.remove("month")  # "El 26 del mes que viene": a month alone invents no day.
    if not unsaid:
        return call
    if len(unsaid) == len(given):
        report_error(ErrorCode.DAY_NOT_SAID, fields=",".join(unsaid))
        return StepOutcome({"status": "day_not_said"}, Step.REQUEST, content.day_not_said)
    return call.model_copy(update=dict.fromkeys(unsaid))


def _said(
    call: CheckAvailabilityArguments,
    field: str,
    heard: str,
    spoken: Sequence[ConversationContent],
) -> bool:
    if field == "day_number" and call.day_number is not None:
        words = _day_number_words(call.day_number, spoken)
    elif field == "relative_day" and call.relative_day is not None:
        key = call.relative_day.strip().casefold()
        words = list(relative_day_phrases(spoken).get(key, ()))
        if not words:  # Not a day the code knows: the day's own check answers it.
            return True
    else:
        words = _names(str(getattr(call, field)), field, spoken)
    return any(f" {plain_words(word)} " in heard for word in words)


def _day_number_words(number: int, spoken: Sequence[ConversationContent]) -> list[str]:
    """Every way the day of the month `number` is said or written, in each language."""
    words = [str(number)]
    for content in spoken:
        moments = content.spoken_moments
        words += [moments.numbers[number], moments.day_numbers[number]]
        words += [f"{number}{suffix}" for suffix in moments.ordinal_suffixes]
        words += [content.booking_briefing.first_of_month] if number == 1 else []
    return words


def _names(value: str, field: str, spoken: Sequence[ConversationContent]) -> list[str]:
    """The weekday or month `value` names, as each language names that same one."""
    listed = [_named(content, field) for content in spoken]
    wanted = plain_words(value)
    for names in listed:
        for index, name in enumerate(names):
            if plain_words(name) == wanted:
                return [same[index] for same in listed]
    return [value]


def name_in_call_language(
    value: str, field: str, content: ConversationContent, also_in: Sequence[ConversationContent]
) -> str:
    """A weekday or month named in any language, as the call's names it; any other word as it
    is, for the day's own check to answer."""
    names = _names(value, field, (content, *also_in))
    return names[0]


def _named(content: ConversationContent, field: str) -> tuple[str, ...]:
    briefing = content.booking_briefing
    return briefing.weekdays if field == "weekday" else briefing.months


def relative_day_phrases(spoken: Sequence[ConversationContent]) -> dict[str, tuple[str, ...]]:
    """The ways a caller says each day named from today, in every language."""
    phrases: dict[str, tuple[str, ...]] = {}
    for content in spoken:
        for key, said in content.booking_briefing.relative_days.items():
            phrases[key] = phrases.get(key, ()) + said
    return phrases


def plain_words(text: str) -> str:
    """Lowercase words without accents or punctuation, one space apart."""
    unaccented = unicodedata.normalize("NFD", text.casefold())
    letters = "".join(char for char in unaccented if not unicodedata.combining(char))
    return " ".join(re.findall(r"\w+", letters))


def relative_day_key(value: str, relative_days: Mapping[str, Sequence[str]]) -> str | None:
    """The day a relative day names: its key as given ("today"), or the key of the longest of
    the locale's phrases found in it, so the caller's own words count ("hoy en la tarde" is
    today, "pasado mañana" the day after tomorrow, not tomorrow); `None` when none is."""
    if (key := value.strip().casefold()) in relative_days:
        return key
    words = f" {plain_words(value)} "
    phrases = [(plain_words(phrase), key) for key, said in relative_days.items() for phrase in said]
    longest_first = sorted(phrases, key=lambda phrase: -len(phrase[0]))
    return next((key for phrase, key in longest_first if f" {phrase} " in words), None)
