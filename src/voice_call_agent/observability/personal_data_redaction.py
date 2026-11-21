"""Redaction of personal data before it reaches logs or traces (constitution §4), and of the
credentials a library may print in a header line."""

import re

# Phone-like digit runs (E.164 or with separators), the personal data most likely to leak.
# Not glued to letters or digits, so ids and hashes such as `CA0123ab` or `es-0123456789ab`
# stay readable.
PHONE_NUMBER_PATTERN = re.compile(r"(?<![\w+])\+?\d[\d\s().-]{6,}\d(?!\w)")
_VISIBLE_PHONE_PREFIX = 3
_VISIBLE_PHONE_SUFFIX = 4


def redact_phone_number(phone: str | None) -> str:
    """Keep the country code and the last 4 digits visible: "+58******4567"."""
    if not phone:
        return "<no number>"
    hidden = len(phone) - _VISIBLE_PHONE_PREFIX - _VISIBLE_PHONE_SUFFIX
    if hidden <= 0:
        return "*" * len(phone)
    return phone[:_VISIBLE_PHONE_PREFIX] + "*" * hidden + phone[-_VISIBLE_PHONE_SUFFIX:]


def redact_person_name(name: str | None) -> str:
    """Keep only the initial of each word: "Ana Pérez" → "A. P."."""
    if not name or not name.strip():
        return "<no name>"
    return " ".join(f"{word[0]}." for word in name.split())


AUTHORIZATION_HEADER_PATTERN = re.compile(
    r"(?P<header>authorization['\"]?\s*[:=,]\s*(?:b?['\"])?(?:(?:token|bearer|basic)\s+)?)"
    r"(?P<credential>[^\s'\",;}]+)",
    re.IGNORECASE,
)
"""An `Authorization` header as a library prints it in a message (`Authorization: Token …`, a
dict's `'Authorization': 'Bearer …'`, or a header list's `('Authorization', 'Token …')`, bytes
included): the credential, after its optional scheme. Bound `extra` fields and exception values
are not rewritten."""


def redact_credentials(text: str) -> str:
    """Hide every `Authorization` header's credential, keeping the header and its scheme:
    "Authorization: Token abc123" → "Authorization: Token <redacted>"."""
    return AUTHORIZATION_HEADER_PATTERN.sub(r"\g<header><redacted>", text)
