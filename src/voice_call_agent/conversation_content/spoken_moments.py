"""Dates, times and the proposal read-back as the agent says them, in the locale's words.

The code states these facts instead of the model working them out: a model that computes a
weekday or reads back a summary gets them wrong (manifest §10, ADR 0019).
"""

from collections.abc import Sequence
from datetime import date, time

from voice_call_agent.conversation_content.content_loader import ConversationContent


def spoken_day(content: ConversationContent, day: date, today: date) -> str:
    """'martes tres de noviembre', 'Tuesday, November third': the weekday, the day as the locale
    says it in a date and the month; and the year when it is not `today`'s, so a date that
    moved to another year is heard ('…, twenty twenty-seven')."""
    words, briefing = content.spoken_moments, content.booking_briefing
    said = words.day.format(
        weekday=briefing.weekdays[day.weekday()],
        day=words.day_numbers[day.day],
        month=briefing.months[day.month - 1],
    )
    if day.year == today.year:
        return said
    year = words.year.format(two_digits=words.numbers[day.year % 100])
    return words.day_with_year.format(day=said, year=year)


def spoken_time(content: ConversationContent, moment: time) -> str:
    """'las tres y media de la tarde': the hour with its article, the minutes and the day part."""
    words = content.spoken_moments
    hour = words.hours[moment.hour % 12]
    part = day_part(content, moment)
    if moment.minute == 0:
        return words.on_the_hour.format(hour=hour, day_part=part)
    minutes = words.minute_names.get(moment.minute, words.numbers[moment.minute])
    return words.past_the_hour.format(hour=hour, minutes=minutes, day_part=part)


def day_part(content: ConversationContent, moment: time) -> str:
    """The part of the day `moment` is said to be in: 'de la tarde', 'in the morning'."""
    parts = reversed(content.spoken_moments.day_parts)
    return next(part for start, part in parts if moment.hour >= start)


def spoken_duration(content: ConversationContent, minutes: int) -> str:
    """'treinta minutos', 'una hora y media', 'dos horas': a service's length in words."""
    words = content.spoken_moments
    hours, rest = divmod(minutes, 60)
    if not hours:
        return words.some_minutes.format(minutes=words.numbers[rest])
    said_hours = (
        words.one_hour if hours == 1 else words.some_hours.format(hours=words.numbers[hours])
    )
    if not rest:
        return said_hours
    said_rest = words.duration_fractions.get(rest) or words.some_minutes.format(
        minutes=words.numbers[rest]
    )
    return words.hours_and_minutes.format(hours=said_hours, minutes=said_rest)


def which_day_question(
    content: ConversationContent, said_date: date, weekday_date: date, today: date
) -> str:
    """'El cuatro de noviembre es miércoles. ¿La cita es para el miércoles cuatro de noviembre o
    para el jueves cinco de noviembre?': the weekdays are the calendar's, never the model's."""
    words, briefing = content.spoken_moments, content.booking_briefing
    return content.which_day.format(
        date=words.date.format(
            day=words.day_numbers[said_date.day], month=briefing.months[said_date.month - 1]
        ),
        weekday=briefing.weekdays[said_date.weekday()],
        said_day=spoken_day(content, said_date, today),
        weekday_day=spoken_day(content, weekday_date, today),
    )


def which_of_two_question(
    content: ConversationContent, first: date, second: date, today: date
) -> str:
    """'¿La cita es para el martes veintisiete de octubre o para el martes tres de
    noviembre?': the two days the caller's words leave."""
    return content.which_of_two.format(
        first_day=spoken_day(content, first, today),
        second_day=spoken_day(content, second, today),
    )


def proposal_read_back(
    content: ConversationContent,
    service: str,
    day: date,
    start: time,
    client_name: str,
    today: date,
    waiting: Sequence[tuple[str, date]] = (),
) -> str:
    """The proposal as the caller hears it before saying yes, built from what will be written,
    and the services that wait for it, each with its day when it is another ('Después seguimos
    con corte y barba, el jueves veintinueve de octubre')."""
    said = {
        "service": service,
        "day": spoken_day(content, day, today),
        "time": spoken_time(content, start),
        "name": client_name,
    }
    if not waiting:
        return content.read_back.format(**said)
    names = [_waiting_said(content, name, its_day, day, today) for name, its_day in waiting]
    joiner = content.booking_flow.choices.said.last_joiner
    listed = joiner.join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]
    return content.read_back_then.format(**said, next=listed)


def day_closed(content: ConversationContent, day: date, today: date) -> str:
    """'El domingo uno de noviembre no se atiende…': the day as the calendar says it."""
    return content.closed_day.format(day=spoken_day(content, day, today))


def day_full(content: ConversationContent, day: date, today: date) -> str:
    """'El martes veintisiete de octubre ya no quedan horas libres…'."""
    return content.no_free_starts.format(day=spoken_day(content, day, today))


def booked_then(
    content: ConversationContent,
    service: str,
    day: date,
    start: time,
    following: str,
    today: date,
) -> str:
    """'Listo, la cita de corte de cabello quedó agendada para el martes…, a las once de la
    mañana. Ahora, la de corte y barba.': the booking done, then the next service asked for."""
    return content.booked_next.format(
        service=_in_a_sentence(service),
        day=spoken_day(content, day, today),
        time=spoken_time(content, start),
        next=_in_a_sentence(following),
    )


def _waiting_said(
    content: ConversationContent, name: str, its_day: date, day: date, today: date
) -> str:
    """A waiting service as the read-back names it: with its day when it is not the proposal's."""
    if its_day == day:
        return _in_a_sentence(name)
    said = spoken_day(content, its_day, today)
    return content.waiting_on_another_day.format(service=_in_a_sentence(name), day=said)


def _in_a_sentence(name: str) -> str:
    """A catalog name inside a sentence: 'Corte de cabello' → 'corte de cabello'; a name whose
    second letter is a capital (an acronym) is kept."""
    return name[:1].lower() + name[1:] if name[1:2].islower() else name


def booking_done(content: ConversationContent, day: date, start: time, today: date) -> str:
    """What the caller hears once the backend confirmed the booking, built from what was booked."""
    return content.booked.format(
        day=spoken_day(content, day, today), time=spoken_time(content, start)
    )
