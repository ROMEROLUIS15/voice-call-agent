"""A turn is clearly in a language when its words hold two of that language's markers or more,
and more than any other's (ADR 0021)."""

import pytest

from voice_call_agent.conversation_content.content_loader import load_supported_contents
from voice_call_agent.practice_schedule.practice_catalog import load_practice_catalog
from voice_call_agent.speech_pipeline.spoken_locale import marker_form, words_locale

CONTENTS = load_supported_contents()
MARKERS = {locale: content.language_markers for locale, content in CONTENTS.items()}


def _forms(locale: str) -> set[str]:
    return {form for marker in MARKERS[locale] for form in marker_form(marker)}


def test_no_word_marks_two_languages_once_accents_and_case_are_removed() -> None:
    assert _forms("es") & _forms("en") == set()


def test_every_marker_is_one_word() -> None:
    assert [m for listed in MARKERS.values() for m in listed if len(marker_form(m)) != 1] == []


def test_words_both_languages_have_are_no_markers() -> None:
    shared = {"me", "no", "a", "he", "son", "once", "sin", "has", "come", "die", "red", "pan"}
    particles = {"de", "del", "la", "y"}  # In people's and services' names.
    assert not (shared | particles | {"use"}) & (_forms("es") | _forms("en"))


@pytest.mark.parametrize(
    ("words", "locale"),
    [
        ("I'd like a haircut", "en"),
        ("I\u2019d like a haircut", "en"),
        ("What\u2019s the price of a shave?", "en"),
        ("QUÉ PRECIO TIENE", "es"),
        ("que precio tiene", "es"),
        ("Haircut", None),
        ("I want", "en"),
        ("the the the", None),  # One word, said again.
        ("quiero un, I want", None),  # As many of each.
        ("Ana Example", None),
        ("Sí, a nombre de Will Smith", None),
    ],
)
def test_the_locale_the_words_are_clearly_in(words: str, locale: str | None) -> None:
    assert words_locale(words, MARKERS) == locale


def test_no_service_of_the_practice_businesses_reads_as_the_other_language() -> None:
    services = [s for b in load_practice_catalog().businesses for s in b.services]
    assert [s.name for s in services if words_locale(s.name, MARKERS) == "en"] == []
    english = [s.name_in("en") for s in services]
    assert [name for name in english if words_locale(name, MARKERS) == "es"] == []
    assert [name for name in english if words_locale(f"quiero un {name}", MARKERS) != "es"] == []
