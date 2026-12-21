"""Local text estimates for development, separate from measured call usage."""

import tiktoken


def count_tokens(text: str, model: str = "gpt-4o") -> int | None:
    """Estimate plain-text tokens with the selected model, or return no estimate."""
    try:
        encoding = tiktoken.encoding_for_model(model)
    except (KeyError, OSError, ValueError):  # not an error: no usable estimate for this model
        return None
    return len(encoding.encode_ordinary(text))
