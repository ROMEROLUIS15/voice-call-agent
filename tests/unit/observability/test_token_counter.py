"""Estimates use the requested model and never substitute another tokenizer."""

from unittest.mock import Mock

import pytest
import tiktoken

from voice_call_agent.observability.token_counter import count_tokens


@pytest.mark.parametrize("model", ["gpt-4o", "gpt2"])
def test_count_tokens_uses_the_requested_model_and_treats_text_as_literal(
    monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    text = "Hello <|endoftext|>"
    encoding = Mock(spec=tiktoken.Encoding)
    encoding.encode_ordinary.return_value = [1, 2, 3]
    load = Mock(return_value=encoding)
    monkeypatch.setattr(tiktoken, "encoding_for_model", load)
    fallback = Mock(side_effect=AssertionError("unexpected fallback"))
    monkeypatch.setattr(tiktoken, "get_encoding", fallback)

    assert count_tokens(text, model) == 3
    load.assert_called_once_with(model)
    encoding.encode_ordinary.assert_called_once_with(text)
    fallback.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(KeyError("unknown model"), id="unknown-model"),
        pytest.param(OSError("tokenizer unavailable"), id="unavailable-assets"),
        pytest.param(ValueError("tokenizer data failed integrity check"), id="invalid-assets"),
    ],
)
def test_count_tokens_returns_no_estimate_without_a_tokenizer(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    load = Mock(side_effect=error)
    fallback = Mock(side_effect=AssertionError("unexpected fallback"))
    monkeypatch.setattr(tiktoken, "encoding_for_model", load)
    monkeypatch.setattr(tiktoken, "get_encoding", fallback)

    assert count_tokens("Hello") is None
    load.assert_called_once_with("gpt-4o")
    fallback.assert_not_called()
