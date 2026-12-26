"""The register the model keeps, tú or usted, is worked out by the code from the business's
greeting and stated in the booking prompt, the goodbye included."""

from datetime import time

from tests.practice_catalogs import MONDAY, TWO_BUSINESSES
from voice_call_agent.conversation_content.business_briefing import booking_prompt
from voice_call_agent.conversation_content.content_loader import load_conversation_content

CONTENT = load_conversation_content()
INFERRED = "Trata a la persona como lo hace el saludo del negocio"


def _prompt(greeting: str) -> str:
    business = TWO_BUSINESSES.business("barbershop").context(None)
    return booking_prompt(
        CONTENT, business.model_copy(update={"greeting": greeting}), MONDAY, time(10, 10)
    )


def test_a_greeting_with_tu_states_tu_for_the_whole_call_and_the_goodbye() -> None:
    prompt = _prompt("Hola, gracias por llamar a Barbería Uno. ¿Qué te gustaría reservar?")
    assert "Trata a la persona de tú" in prompt and "al despedirte" in prompt
    assert INFERRED not in prompt


def test_a_greeting_with_usted_states_usted() -> None:
    prompt = _prompt("Buenos días, Barbería Uno. ¿En qué le puedo ayudar?")
    assert "Trata a la persona de usted" in prompt and "al despedirte" in prompt
    assert INFERRED not in prompt


def test_a_greeting_without_a_clear_register_keeps_the_greeting_as_the_guide() -> None:
    for greeting in ("Barbería Uno, buenos días.", "Hola, ¿en qué te puedo ayudar? Usted dirá."):
        prompt = _prompt(greeting)
        assert INFERRED in prompt
        assert "Trata a la persona de tú" not in prompt
        assert "Trata a la persona de usted" not in prompt
