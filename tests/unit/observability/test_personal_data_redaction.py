from voice_call_agent.observability.personal_data_redaction import (
    redact_credentials,
    redact_person_name,
    redact_phone_number,
)


def test_phone_keeps_country_code_and_last_digits() -> None:
    assert redact_phone_number("+584121234567") == "+58******4567"


def test_short_phone_is_fully_hidden() -> None:
    assert redact_phone_number("+12345") == "******"


def test_missing_phone() -> None:
    assert redact_phone_number(None) == "<no number>"


def test_name_keeps_only_initials() -> None:
    assert redact_person_name("Ana Pérez") == "A. P."
    assert redact_person_name("  ") == "<no name>"


def test_an_authorization_header_keeps_its_scheme_and_loses_its_credential() -> None:
    assert redact_credentials("> Authorization: Token abc123") == (
        "> Authorization: Token <redacted>"
    )
    assert redact_credentials("'authorization': 'Bearer a.b-c'") == (
        "'authorization': 'Bearer <redacted>'"
    )
    assert redact_credentials("Authorization=Basic dXNlcjpwYXNz") == (
        "Authorization=Basic <redacted>"
    )
    assert redact_credentials("Authorization: abc123") == "Authorization: <redacted>"
    assert redact_credentials("no credential here") == "no credential here"


def test_a_header_list_as_python_prints_it_loses_its_credential() -> None:
    assert redact_credentials("[('Authorization', 'Token abc123')]") == (
        "[('Authorization', 'Token <redacted>')]"
    )
    assert redact_credentials("[(b'Authorization', b'Bearer abc123')]") == (
        "[(b'Authorization', b'Bearer <redacted>')]"
    )
