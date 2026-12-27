"""The English content: dates, times, durations and the read-back said the way English speakers
say them, from the locale's own files, with the same facts as in Spanish."""

from datetime import date, time

from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.said_day import relative_day_key, said_day
from voice_call_agent.conversation_content.business_briefing import booking_prompt
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.conversation_content.spoken_moments import (
    proposal_read_back,
    spoken_day,
    spoken_duration,
    spoken_time,
    which_day_question,
)

EN = load_conversation_content("en")
ES = load_conversation_content("es")


def test_the_english_content_loads_complete() -> None:
    assert EN.locale == "en"
    assert EN.version.startswith("en-") and EN.version != ES.version


def test_a_day_is_its_weekday_month_and_ordinal() -> None:
    assert spoken_day(EN, date(2026, 10, 27), MONDAY) == "Tuesday, October twenty-seventh"
    assert spoken_day(EN, date(2026, 11, 1), MONDAY) == "Sunday, November first"
    assert spoken_day(ES, date(2026, 10, 27), MONDAY) == "martes veintisiete de octubre"


def test_a_time_is_said_with_its_part_of_the_day() -> None:
    assert spoken_time(EN, time(11, 0)) == "eleven in the morning"
    assert spoken_time(EN, time(15, 30)) == "three thirty in the afternoon"
    assert spoken_time(EN, time(9, 5)) == "nine oh five in the morning"
    assert spoken_time(EN, time(19, 45)) == "seven forty-five in the evening"
    assert spoken_time(ES, time(15, 30)) == "las tres y media de la tarde"


def test_a_duration_is_said_in_words() -> None:
    said = {minutes: spoken_duration(EN, minutes) for minutes in (30, 60, 75, 90, 120)}
    assert said == {
        30: "thirty minutes",
        60: "an hour",
        75: "an hour and fifteen minutes",
        90: "an hour and a half",
        120: "two hours",
    }
    assert spoken_duration(ES, 75) == "una hora y cuarto"


def test_the_which_day_question_names_both_days() -> None:
    assert which_day_question(EN, date(2026, 11, 4), date(2026, 11, 5), MONDAY) == (
        "November fourth is a Wednesday. Is the appointment for Wednesday, November fourth or for "
        "Thursday, November fifth?"
    )
    assert which_day_question(ES, date(2026, 11, 4), date(2026, 11, 5), MONDAY).startswith(
        "El cuatro de noviembre es miércoles."
    )


def test_the_read_back_keeps_every_fact() -> None:
    said = proposal_read_back(EN, "Haircut", date(2026, 10, 27), time(11, 0), "Ana Ejemplo", MONDAY)
    assert said == (
        "To confirm: Haircut, on Tuesday, October twenty-seventh, at eleven in the morning, "
        "under the name Ana Ejemplo."
    )


def test_a_day_number_said_as_an_ordinal_counts_as_said() -> None:
    call = CheckAvailabilityArguments(service_id="haircut", day_number=26)
    for words in ("For the 26th, please.", "On the twenty-sixth.", "The 26 works."):
        assert said_day(call, words, EN) is call


def test_relative_days_in_english_words() -> None:
    days = EN.booking_briefing.relative_days
    assert relative_day_key("the day after tomorrow", days) == "day_after_tomorrow"
    assert relative_day_key("tomorrow morning", days) == "tomorrow"
    assert relative_day_key("this afternoon", days) == "today"


def test_the_free_times_and_why_a_time_is_refused_in_english() -> None:
    from decimal import Decimal

    from voice_call_agent.booking_flow.booking_state import TimeChoice
    from voice_call_agent.booking_flow.spoken_free_times import free_times_said
    from voice_call_agent.scheduling_backend.scheduling_models import (
        OpeningHours,
        ServiceOffering,
    )

    repair = ServiceOffering(id="repair", name="Repair", duration_min=120, price=Decimal(90))
    starts = [time(9, 0), time(9, 30), time(10, 0), time(16, 0)]
    choice = TimeChoice(
        service=repair,
        day=date(2026, 11, 20),
        starts=starts,
        taken=time(17, 0),
        offered_at_turn=1,
        hours=OpeningHours(opens=time(9, 0), closes=time(18, 0)),
    )
    assert free_times_said(EN, choice, MONDAY) == (
        "At five in the afternoon there is not enough time: the service takes two hours and we are "
        "open until six in the evening, so the latest it can start is four in the afternoon. "
        "On Friday, November twentieth the appointment can start between nine in the morning and "
        "ten in the morning and at four in the afternoon. What time would you like?"
    )


def test_an_english_booking_prompt_lists_the_english_names_and_the_original_without_one() -> None:
    business = TWO_BUSINESSES.business("barbershop").context(None)
    english = booking_prompt(EN, business, MONDAY, time(10, 10))
    assert "- Haircut [haircut]: 30 minutes" in english
    assert "- Corte y barba [full]: 60 minutes" in english  # No English name entered.
    spanish = booking_prompt(ES, business, MONDAY, time(10, 10))
    assert "- Corte [haircut]: 30 minutos" in spanish and "Haircut" not in spanish
