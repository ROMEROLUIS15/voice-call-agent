from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.settings_factory import make_service_settings
from voice_call_agent.settings.sections import LanguageModelProvider, LogFormat, ReasoningEffort


def test_a_local_env_file_does_not_reach_the_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("ENVIRONMENT=development\nLOG_FORMAT=text\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    settings = make_service_settings()
    assert settings.http_hardening().is_production
    assert settings.log_format is LogFormat.JSON


def test_complete_settings_enable_both_entries() -> None:
    settings = make_service_settings()
    assert settings.twilio_media_streams() is not None
    assert settings.whatsapp_calling() is not None


def test_missing_group_disables_its_entry() -> None:
    settings = make_service_settings(
        public_base_url=None, twilio_account_sid=None, twilio_auth_token=None
    )
    assert settings.twilio_media_streams() is None
    assert settings.whatsapp_calling() is not None


def test_partial_twilio_group_fails_at_startup() -> None:
    with pytest.raises(ValidationError, match="Twilio"):
        make_service_settings(twilio_auth_token=None)


def test_partial_whatsapp_group_fails_at_startup() -> None:
    with pytest.raises(ValidationError, match="WhatsApp"):
        make_service_settings(whatsapp_app_secret=None)


def test_selected_llm_provider_needs_its_key() -> None:
    with pytest.raises(ValidationError, match="openai"):
        make_service_settings(llm_provider="openai")


def test_language_model_section_carries_the_selected_key() -> None:
    section = make_service_settings(llm_provider="google", google_api_key="g-key").language_model()
    assert section.provider is LanguageModelProvider.GOOGLE
    assert section.api_key.get_secret_value() == "g-key"


def test_openrouter_is_the_default_provider_and_needs_its_own_key() -> None:
    with pytest.raises(ValidationError, match="openrouter"):
        make_service_settings(openrouter_api_key=None, groq_api_key="groq-key")
    section = make_service_settings().language_model()
    assert section.provider is LanguageModelProvider.OPENROUTER
    assert section.api_key.get_secret_value() == "or-key"


def test_groq_directly_needs_its_own_key() -> None:
    with pytest.raises(ValidationError, match="groq"):
        make_service_settings(llm_provider="groq")
    section = make_service_settings(llm_provider="groq", groq_api_key="groq-key").language_model()
    assert section.provider is LanguageModelProvider.GROQ


def test_validation_errors_do_not_echo_the_input() -> None:
    with pytest.raises(ValidationError) as error:
        make_service_settings(port="token-pasted-in-the-wrong-variable")
    assert "token-pasted-in-the-wrong-variable" not in str(error.value)


def test_secrets_are_masked_in_repr() -> None:
    assert "twilio-auth-token" not in repr(make_service_settings())


def test_supervision_and_logging_defaults() -> None:
    settings = make_service_settings()
    assert settings.call_supervision().max_concurrent_calls >= 1
    assert settings.logging_output().output_format is LogFormat.JSON


def test_concurrency_limit_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        make_service_settings(max_concurrent_calls=0).call_supervision()


def test_speech_ends_a_paused_turn_after_three_and_a_half_seconds_unless_configured() -> None:
    # Flux's own default, 5 s, left a caller who paused mid-sentence waiting over 6 s.
    assert make_service_settings().speech().eot_timeout_ms == 3500
    assert make_service_settings(stt_eot_timeout_ms=1800).speech().eot_timeout_ms == 1800
    with pytest.raises(ValidationError):
        make_service_settings(stt_eot_timeout_ms=100)


def test_flux_eager_end_of_turn_is_off_unless_a_threshold_is_configured() -> None:
    assert make_service_settings().speech().eager_eot_threshold is None
    assert make_service_settings(stt_eager_eot_threshold=0.5).speech().eager_eot_threshold == 0.5


def test_a_call_locked_to_english_speaks_with_helena_unless_configured() -> None:
    assert make_service_settings().speech().tts_voice_en == "aura-2-helena-en"
    assert make_service_settings(tts_voice_en="aura-2-thalia-en").speech().tts_voice_en == (
        "aura-2-thalia-en"
    )


def test_the_model_reasons_with_low_effort_unless_configured() -> None:
    assert make_service_settings().language_model().reasoning_effort is ReasoningEffort.LOW
    configured = make_service_settings(llm_reasoning_effort="none")
    assert configured.language_model().reasoning_effort is ReasoningEffort.NONE
    with pytest.raises(ValidationError):
        make_service_settings(llm_reasoning_effort="extreme")


def test_the_model_has_three_seconds_to_show_life_unless_configured() -> None:
    assert make_service_settings().language_model().stall_timeout_seconds == 3.0
    configured = make_service_settings(llm_stall_timeout_seconds=2.0)
    assert configured.language_model().stall_timeout_seconds == 2.0
    with pytest.raises(ValidationError):
        make_service_settings(llm_stall_timeout_seconds=0)


@pytest.mark.parametrize("threshold", [0.2, 0.8, 0.9])
def test_an_eager_threshold_must_lie_below_the_end_of_turn_threshold(threshold: float) -> None:
    # A prediction at or above the end of turn's own confidence would never come before it.
    with pytest.raises(ValidationError):
        make_service_settings(stt_eager_eot_threshold=threshold)
