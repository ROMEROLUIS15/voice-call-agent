"""What the code says when it offers the free times, and why a time asked for is not among them.

Every phrase comes from the business's hours, the service's duration and the starts offered:
two businesses with different hours, durations and intervals say different things.
"""

from datetime import date, time
from decimal import Decimal

from voice_call_agent.booking_flow.booking_state import TimeChoice
from voice_call_agent.booking_flow.spoken_free_times import free_times_said, requested_for_model
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.conversation_content.spoken_moments import spoken_duration
from voice_call_agent.scheduling_backend.scheduling_models import OpeningHours, ServiceOffering

CONTENT = load_conversation_content()
FRIDAY = date(2026, 11, 20)
# A repair shop open 09:00 to 18:00; a two-hour service; starts every 30 minutes, with an
# appointment from 14:00 to 16:00 that leaves 09:00 to 12:00 and 16:00.
SHOP = OpeningHours(opens=time(9, 0), closes=time(18, 0))
REPAIR = ServiceOffering(id="repair", name="Reparación", duration_min=120, price=Decimal(90))
REPAIR_STARTS = [time(9, 0), time(9, 30), time(10, 0), time(10, 30), time(11, 0)]
REPAIR_STARTS += [time(11, 30), time(12, 0), time(16, 0)]
# A clinic open 08:00 to 13:00; a 45-minute cleaning; starts every 15 minutes, all free.
CLINIC = OpeningHours(opens=time(8, 0), closes=time(13, 0))
CLEANING = ServiceOffering(id="cleaning", name="Limpieza", duration_min=45, price=None)
CLINIC_STARTS = [time(8 + m // 60, m % 60) for m in range(0, 4 * 60 + 15 + 1, 15)]


def _said(
    service: ServiceOffering, starts: list[time], hours: OpeningHours, asked: time | None
) -> str:
    choice = TimeChoice(
        service=service, day=FRIDAY, starts=starts, taken=asked, offered_at_turn=1, hours=hours
    )
    return free_times_said(CONTENT, choice, date(2026, 10, 26))


def test_the_offer_says_when_the_service_can_start_not_when_the_business_closes() -> None:
    assert _said(REPAIR, REPAIR_STARTS[:7], SHOP, None) == (
        "El viernes veinte de noviembre la cita puede empezar entre las nueve de la mañana y "
        "las doce del mediodía. ¿A qué hora sería?"
    )
    assert _said(REPAIR, REPAIR_STARTS, SHOP, None) == (
        "El viernes veinte de noviembre la cita puede empezar entre las nueve de la mañana y "
        "las doce del mediodía y a las cuatro de la tarde. ¿A qué hora sería?"
    )


def test_a_time_open_but_too_late_for_the_service_says_its_length_and_the_latest_start() -> None:
    said = _said(REPAIR, REPAIR_STARTS, SHOP, time(17, 0))
    assert said.startswith(
        "A las cinco de la tarde no alcanza el tiempo: el servicio dura dos horas y se atiende "
        "hasta las seis de la tarde, así que lo más tarde que puede empezar es a las cuatro de "
        "la tarde. "
    )
    clinic = _said(CLEANING, CLINIC_STARTS, CLINIC, time(12, 30))
    assert (
        "el servicio dura cuarenta y cinco minutos y se atiende hasta la una de la tarde" in clinic
    )
    assert "lo más tarde que puede empezar es a las doce y cuarto del mediodía" in clinic


def test_a_time_when_the_business_is_closed_says_the_hours() -> None:
    assert _said(REPAIR, REPAIR_STARTS, SHOP, time(19, 0)).startswith(
        "A las siete de la tarde no se atiende: ese día el horario es de las nueve de la mañana a "
        "las seis de la tarde. "
    )


def test_a_time_between_two_starts_offers_the_nearest_ones_without_naming_an_interval() -> None:
    said = _said(REPAIR, REPAIR_STARTS, SHOP, time(10, 40))
    assert said.startswith(
        "A las diez y cuarenta de la mañana no puedo agendarla; las horas más cercanas son las "
        "diez y media de la mañana y las once de la mañana. "
    )
    assert "cada" not in said and "media hora" not in said


def test_a_free_time_that_runs_into_the_next_appointment_says_the_service_s_length() -> None:
    assert _said(REPAIR, REPAIR_STARTS, SHOP, time(13, 0)).startswith(
        "A la una de la tarde no alcanza el tiempo: el servicio dura dos horas y hay otra cita "
        "después. "
    )


def test_the_model_is_told_the_same_reason() -> None:
    choice = TimeChoice(
        service=REPAIR,
        day=FRIDAY,
        starts=REPAIR_STARTS,
        taken=time(17, 0),
        offered_at_turn=1,
        hours=SHOP,
    )
    told = requested_for_model(CONTENT, choice)
    assert "dura 120 minutos" in told and "las cuatro de la tarde" in told


def test_durations_are_said_in_words() -> None:
    said = {minutes: spoken_duration(CONTENT, minutes) for minutes in (30, 45, 60, 75, 90, 120)}
    assert said == {
        30: "treinta minutos",
        45: "cuarenta y cinco minutos",
        60: "una hora",
        75: "una hora y cuarto",
        90: "una hora y media",
        120: "dos horas",
    }
