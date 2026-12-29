"""Whether what a caller said so far stops in the middle of a sentence.

Code decides it from the last words, with the endings of every loaded language at once, since
callers mix them. Accents decide ("el" is open, "él" is not), so this does not compare words as
`booking_flow.spoken_words` does, which drops them.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable

from voice_call_agent.conversation_content.content_loader import ConversationContent

_PIECE = re.compile(r"[^\W_]+(?:'[^\W\d_]+)?|[.…,;:?!]")
_SENTENCE_ENDS = frozenset(".…")
_FINISHED = ("?", "!")


def _pieces(text: str) -> list[str]:
    """Words and punctuation, lowercase, accents kept."""
    composed = unicodedata.normalize("NFC", text.casefold().replace("\u2019", "'"))
    return _PIECE.findall(composed)


def _is_word(piece: str) -> bool:
    return piece[0].isalnum()


def unfinished_phrases(contents: Iterable[ConversationContent]) -> Callable[[str], bool]:
    """Tells whether a text is unfinished, with the endings of all of `contents`."""
    endings = [content.unfinished_endings for content in contents]
    open_words = frozenset(word for each in endings for word in each.open_words)
    closed = tuple(_pieces(phrase) for each in endings for phrase in each.closed_phrases)
    changes = tuple(_pieces(phrase) for each in endings for phrase in each.opening_changes)
    lead_ins = frozenset(word for each in endings for word in each.lead_ins)
    alone = frozenset(word for each in endings for word in each.closed_alone)

    def unfinished(text: str) -> bool:
        if text.rstrip().endswith(_FINISHED):
            return False
        pieces = _pieces(text)
        while pieces and not _is_word(pieces[-1]):
            pieces.pop()
        if not pieces or any(pieces[-len(phrase) :] == phrase for phrase in closed):
            return False
        words = [piece for piece in pieces if _is_word(piece)]
        if len(words) == 1 and words[0] in alone:
            return False
        return pieces[-1] in open_words or _opens_a_change(pieces, changes, lead_ins)

    return unfinished


def _opens_a_change(
    pieces: list[str], changes: tuple[list[str], ...], lead_ins: frozenset[str]
) -> bool:
    """The last sentence ends on an opening change that does not close what it says: nothing
    comes before it, or a lead-in does ("el lunes no, mejor"), commas aside."""
    start = len(pieces)
    while start and pieces[start - 1] not in _SENTENCE_ENDS:
        start -= 1
    words = [piece for piece in pieces[start:] if _is_word(piece)]
    return any(
        words[-len(change) :] == change
        and (len(words) == len(change) or words[-len(change) - 1] in lead_ins)
        for change in changes
    )
