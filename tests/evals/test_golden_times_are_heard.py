"""Every time a golden case books is one its caller said, as the flow checks it (ADR 0019): a case
whose time the code refused could not be booked, whatever the model does. Free, unlike the model
evals, where such a refusal was first seen."""

from datetime import time

import pytest

from evals.golden_cases import EvalLevel, GoldenCase, load_golden_dataset, runnable_cases
from voice_call_agent.booking_flow.requested_day import service_words
from voice_call_agent.booking_flow.time_check import HeardTimes
from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.practice_schedule.practice_catalog import load_practice_catalog

SPOKEN = tuple(load_supported_contents().values())
CHOSEN_BY_PLACE = {"last-start-of-a-long-service-at-a-dental-clinic"}
"""The caller picks "the last one": no time is said."""


def _booked(case: GoldenCase) -> bool:
    return case.expected.tool_call is not None and case.id not in CHOSEN_BY_PLACE


CASES = {
    case.id: case
    for level in (EvalLevel.CONVERSATION, EvalLevel.MODEL)
    for case in runnable_cases(load_golden_dataset(), level)
    if _booked(case)
}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_the_time_a_case_books_is_heard(case: GoldenCase) -> None:
    assert case.expected.tool_call is not None and case.business is not None
    booked = case.expected.tool_call.arguments
    catalog = load_practice_catalog().business(case.business).services
    turns = [turn.says for turn in case.turns]
    heard = HeardTimes(lambda: " ".join(turns), lambda: turns, SPOKEN)
    start = time.fromisoformat(booked["start"])
    assert heard.requested(start, None, *service_words(catalog, booked["service_id"])) == start


@pytest.mark.parametrize("service_id", ["haircut", "shave"])
@pytest.mark.parametrize(
    "turn",
    [
        "Quiero un corte de cabello y un afeitado para mañana a las once de la mañana.",
        "Un afeitado y un corte de cabello a las once de la mañana, por favor.",
        "I'd like a haircut and a shave tomorrow at eleven in the morning.",
        "At eleven in the morning, a shave and a haircut.",
    ],
)
def test_one_time_said_for_two_services_is_heard_for_both(turn: str, service_id: str) -> None:
    catalog = load_practice_catalog().business("practice-barbershop").services
    heard = HeardTimes(lambda: turn, lambda: [turn], SPOKEN)
    assert heard.requested(time(11), None, *service_words(catalog, service_id)) == time(11)


@pytest.mark.parametrize(
    "turns",
    [
        ["Un corte a las diez de la mañana y un afeitado a las once de la mañana."],
        ["Un corte a las diez de la mañana.", "Y también un afeitado a las once de la mañana."],
    ],
)
def test_each_service_keeps_its_own_time_when_a_word_of_its_name_is_shared(
    turns: list[str],
) -> None:
    catalog = load_practice_catalog().business("practice-barbershop").services  # Two "cortes".
    heard = HeardTimes(lambda: " ".join(turns), lambda: turns, SPOKEN)
    haircut, shave = service_words(catalog, "haircut"), service_words(catalog, "shave")
    assert heard.requested(time(10), None, *haircut) == time(10)
    assert heard.requested(time(11), None, *haircut) is None
    assert heard.requested(time(11), None, *shave) == time(11)
