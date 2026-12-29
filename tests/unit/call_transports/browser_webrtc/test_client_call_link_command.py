"""The development command that makes a link."""

import pytest

from voice_call_agent.call_transports.browser_webrtc import client_call_link
from voice_call_agent.call_transports.browser_webrtc.client_call_link import verify_call_link
from voice_call_agent.settings.service_settings import ServiceSettings

SECRET = "test-link-secret-of-at-least-32-characters"
ARGUMENTS = [
    "--line=+13055550101",
    "--caller=+13055550177",
    "--business-name=Barbería Local",
    "--base-url=http://localhost:8000/",
]


def test_it_prints_a_link_the_service_accepts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in {
        "DEEPGRAM_API_KEY": "dg-key",
        "OPENROUTER_API_KEY": "or-key",
        "CLIENT_CALL_LINK_SECRET": SECRET,
        "SCHEDULING_BACKEND": "practice",
        "ENVIRONMENT": "development",
    }.items():
        monkeypatch.setenv(name, value)
    client_call_link.main(ARGUMENTS)
    url = capsys.readouterr().out.strip()
    assert url.startswith("http://localhost:8000/call#v1.")
    client_call = ServiceSettings().client_call()
    assert client_call is not None
    link = verify_call_link(url.split("#", 1)[1], client_call.link_secret)
    assert (link.line, link.caller) == ("+13055550101", "+13055550177")


def test_without_the_secret_it_says_which_variable_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    with pytest.raises(SystemExit):
        client_call_link.main(ARGUMENTS)
    assert "CLIENT_CALL_LINK_SECRET" in capsys.readouterr().err
