import re

from voice_call_agent.call_session.session_builders import (
    build_browser_session,
    build_client_link_session,
    build_twilio_session,
    build_whatsapp_session,
)


def test_whatsapp_identity_is_verified() -> None:
    session = build_whatsapp_session("wacid.1", "584121234567", "15550001111")
    assert session.identity_verified
    assert session.caller_phone == "+584121234567"


def test_twilio_identity_is_not_verified() -> None:
    session = build_twilio_session("CA1", "+584121234567", "+13055550100")
    assert not session.identity_verified
    assert session.dialed_phone == "+13055550100"


def test_withheld_caller_id_does_not_break_the_session() -> None:
    assert build_twilio_session("CA1", "anonymous", "+13055550100").caller_phone is None


def test_trace_context_carries_the_channel_as_a_label() -> None:
    context = build_twilio_session("CA1", None, None).trace_context()
    assert context.call_id == "CA1"
    assert context.channel_label == "twilio"


def test_browser_practice_call_has_a_fictitious_caller_and_no_verified_identity() -> None:
    session = build_browser_session("practice-1")
    assert session.caller_phone is not None
    assert re.fullmatch(r"\+120255501\d{2}", session.caller_phone)  # 555-0100 to 555-0199.
    assert session.dialed_phone is None
    assert not session.identity_verified
    assert session.trace_context().channel_label == "browser"


def test_a_practice_call_carries_the_line_it_dialed() -> None:
    assert build_browser_session("practice-1", "+1 (202) 555-0103").dialed_phone == "+12025550103"
    assert build_browser_session("practice-1").dialed_phone is None


def test_a_client_link_call_has_the_links_caller_and_line_and_no_verified_identity() -> None:
    session = build_client_link_session("link-1", "+13055550177", "+13055550101")
    assert session.caller_phone == "+13055550177"
    assert session.dialed_phone == "+13055550101"
    assert not session.identity_verified  # A link can be forwarded.
    assert session.line_kind == "twilio"  # The contract's kind for a dialed line.
    assert session.trace_context().channel_label == "client_link"
