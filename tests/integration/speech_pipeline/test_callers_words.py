"""In a whole call, a model that passes a day the caller's words no longer leave is not
followed: the code asks, and takes what the caller answers (ADR 0019)."""

from tests.browser_peer import reported_error_codes
from tests.integration.speech_pipeline.booking_call import a_booking_call
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome

_CORRECTED = (
    "Quiero un corte para el martes, no, mejor el miércoles a las cuatro de la tarde, a nombre "
    "de Ana Ejemplo."
)


async def test_a_day_the_caller_corrected_is_asked_about_and_their_answer_is_booked() -> None:
    # The scripted model passes Tuesday the 27th, the day replaced, both times.
    with reported_error_codes() as codes:
        async with a_booking_call(answer_wait_secs=60) as call:
            await call.line_said("Hola")
            await call.says(_CORRECTED)
            await call.line_said(
                "¿La cita es para el martes veintisiete de octubre o para el miércoles "
                "veintiocho de octubre?"
            )
            await call.says("El miércoles.")
            await call.line_said("¿Está bien así?")
            assert "miércoles veintiocho de octubre" in call.last_line
            await call.says("Sí, está bien.")
            await call.line_said("¿Algo más")
    assert call.trace.outcome is CallOutcome.BOOKED
    assert codes.count("DAY_CORRECTED") == 1
