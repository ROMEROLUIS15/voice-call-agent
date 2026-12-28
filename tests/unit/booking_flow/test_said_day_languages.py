"""A day may be named in either language, whatever the call's (ADR 0021); one the caller never
said in any is still refused."""

from datetime import date

import pytest

from voice_call_agent.booking_flow.flow_arguments import CheckAvailabilityArguments
from voice_call_agent.booking_flow.requested_day import HeardDays, requested_day
from voice_call_agent.booking_flow.step_outcomes import StepOutcome
from voice_call_agent.conversation_content.content_loader import load_supported_contents

CONTENTS = load_supported_contents()
TODAY = date(2026, 10, 26)  # A Monday.
TUESDAY = date(2026, 10, 27)


def _asked(locale: str, words: str, **day: object) -> object:
    call = CheckAvailabilityArguments.model_validate({"service_id": "haircut", **day})
    heard = HeardDays(lambda: words, tuple(CONTENTS.values()))
    return requested_day(call, CONTENTS[locale], TODAY, heard)


@pytest.mark.parametrize("locale", ["es", "en"])
@pytest.mark.parametrize(
    ("words", "day", "expected"),
    [
        ("on Tuesday at three", {"weekday": "martes"}, TUESDAY),
        ("el martes a las tres", {"weekday": "Tuesday"}, TUESDAY),
        ("on Tuesday at three", {"weekday": "Tuesday"}, TUESDAY),
        ("tomorrow, please", {"relative_day": "mañana"}, TUESDAY),
        ("para mañana", {"relative_day": "tomorrow"}, TUESDAY),
        ("el veintisiete", {"day_number": 27}, TUESDAY),
        ("the twenty-seventh of October", {"day_number": 27, "month": "octubre"}, TUESDAY),
        ("el veintisiete de octubre", {"day_number": 27, "month": "October"}, TUESDAY),
    ],
)
def test_a_day_said_in_either_language_is_the_callers(
    locale: str, words: str, day: dict[str, object], expected: date
) -> None:
    assert _asked(locale, words, **day) == expected


@pytest.mark.parametrize("locale", ["es", "en"])
@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("A haircut, please", {"weekday": "martes"}),
        ("Quiero un corte", {"weekday": "Tuesday"}),
        ("on Wednesday", {"weekday": "martes"}),
        ("el miércoles", {"weekday": "Tuesday"}),
        ("tomorrow", {"relative_day": "hoy"}),
        ("in March", {"month": "mayo", "weekday": "lunes"}),
        ("the twenty-sixth", {"day_number": 27}),
    ],
)
def test_a_day_never_said_in_any_language_is_refused(
    locale: str, words: str, day: dict[str, object]
) -> None:
    outcome = _asked(locale, words, **day)
    assert isinstance(outcome, StepOutcome)
    assert outcome.result == {"status": "day_not_said"}
    assert outcome.said == CONTENTS[locale].day_not_said
