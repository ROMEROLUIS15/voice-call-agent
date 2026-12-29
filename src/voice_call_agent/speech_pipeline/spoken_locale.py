"""Which supported language a turn's words are clearly in (ADR 0021).

The speech-to-text tags each final transcript with a language, and tags some turns wrongly: it can
write English words correctly and call them Spanish. Frequent function words of each language,
kept with its content (`language_markers`), show it: a turn is clearly in the language with at
least `MIN_MARKERS` different ones and more than any other. Otherwise the words say nothing and
the tag decides.
"""

import re
import unicodedata
from collections.abc import Collection, Mapping

MIN_MARKERS = 2
"""A single word of another language, such as a service's name, says nothing about the turn."""

_WORD = re.compile(r"\w+(?:'\w+)*")


def marker_form(text: str) -> list[str]:
    """The words of a text as markers are compared: lowercase, no accents, straight apostrophes;
    a contraction is one word."""
    unaccented = unicodedata.normalize("NFD", text.casefold().replace("\u2019", "'"))
    return _WORD.findall("".join(c for c in unaccented if not unicodedata.combining(c)))


def words_locale(text: str, markers: Mapping[str, Collection[str]]) -> str | None:
    """The locale of `markers` the words are clearly in; `None` when they are not."""
    words = set(marker_form(text))
    found = {
        locale: len(words & {form for marker in listed for form in marker_form(marker)})
        for locale, listed in markers.items()
    }
    best = max(found, key=found.__getitem__, default=None)
    if best is None or found[best] < MIN_MARKERS or list(found.values()).count(found[best]) > 1:
        return None
    return best
