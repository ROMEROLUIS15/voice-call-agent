"""The composition root wires every real component without touching the network."""

import pytest

from tests.settings_factory import make_service_settings
from voice_call_agent.adapters.cronix_scheduling_api.cronix_backend import CronixSchedulingBackend
from voice_call_agent.call_transports.twilio_media_streams.call_termination import (
    TwilioCallTerminator,
)
from voice_call_agent.call_transports.whatsapp_calling.call_acceptance import (
    WhatsAppCallAcceptor,
)
from voice_call_agent.practice_schedule.in_memory_schedule import InMemorySchedule
from voice_call_agent.practice_schedule.practice_catalog import load_practice_catalog
from voice_call_agent.service_composition import compose_service
from voice_call_agent.settings.sections import SpeechSettings
from voice_call_agent.settings.settings_errors import IncompleteSettingsError
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner


def test_both_entries_are_wired_when_configured() -> None:
    components = compose_service(make_service_settings(max_concurrent_calls=3))
    assert isinstance(components.conversation_runner, PipecatConversationRunner)
    assert isinstance(components.call_terminator, TwilioCallTerminator)
    assert isinstance(components.call_acceptor, WhatsAppCallAcceptor)
    assert components.supervisor.can_accept_call()


def test_disabled_entries_get_no_components() -> None:
    components = compose_service(
        make_service_settings(
            public_base_url=None,
            twilio_account_sid=None,
            twilio_auth_token=None,
            whatsapp_access_token=None,
            whatsapp_phone_number_id=None,
            whatsapp_app_secret=None,
            whatsapp_verify_token=None,
        )
    )
    assert components.call_terminator is None
    assert components.call_acceptor is None


def test_the_practice_schedule_is_wired_only_when_chosen() -> None:
    assert compose_service(make_service_settings()).business_resolver is None
    practice = compose_service(
        make_service_settings(scheduling_backend="practice", environment="development")
    )
    assert isinstance(practice.business_resolver, InMemorySchedule)


def test_the_practice_page_gets_a_line_per_practice_number() -> None:
    assert compose_service(make_service_settings()).practice_lines == ()
    practice = compose_service(
        make_service_settings(scheduling_backend="practice", environment="development")
    )
    names = {line.business_name for line in practice.practice_lines}
    assert names == {business.name for business in load_practice_catalog().businesses}


def test_the_scheduling_api_is_wired_as_backend_and_resolver_when_chosen() -> None:
    components = compose_service(
        make_service_settings(
            scheduling_backend="api",
            scheduling_api_url="https://api.example.com/functions/v1/phone-agent-api",
            scheduling_api_signing_secret="s3cret",
        )
    )
    assert isinstance(components.business_resolver, CronixSchedulingBackend)


def test_an_api_backend_offers_the_configured_practice_lines() -> None:
    components = compose_service(
        make_service_settings(
            scheduling_backend="api",
            scheduling_api_url="https://api.example.com/functions/v1/phone-agent-api",
            scheduling_api_signing_secret="s3cret",
            practice_lines="+13055550101=Barbería Local",
        )
    )
    assert [(line.number, line.business_name) for line in components.practice_lines] == [
        ("+13055550101", "Barbería Local")
    ]


def test_a_supported_locale_without_a_voice_stops_the_service_at_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A call switched to that locale would otherwise fail mid-call, on the caller's first turn."""
    only_spanish = property(lambda speech: {"es": speech.tts_voice})
    monkeypatch.setattr(SpeechSettings, "voices", only_spanish)
    with pytest.raises(IncompleteSettingsError, match="en"):
        compose_service(make_service_settings())
