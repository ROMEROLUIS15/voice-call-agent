"""The words that show a caller's sentence is not over (`speech_pipeline.unfinished_phrase`)."""

from pydantic import BaseModel, ConfigDict


class UnfinishedEndings(BaseModel):
    """One locale's endings. Words are compared as written, accents included: "el" opens a
    phrase, "él" closes one."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    open_words: tuple[str, ...]
    """A sentence that ends on one of them is not over."""
    closed_phrases: tuple[str, ...]
    """Phrases that end on an open word and are complete anyway ("la una", one o'clock)."""
    closed_alone: tuple[str, ...]
    """Open words that are a whole answer when they are all that was said ("una", at one)."""
    opening_changes: tuple[str, ...]
    """Words that announce a change: the sentence is open when they start it or follow a
    lead-in, and complete when they close what it says ("el martes es mejor")."""
    lead_ins: tuple[str, ...]
    """Words that may come before an opening change without closing anything ("pues mejor")."""
