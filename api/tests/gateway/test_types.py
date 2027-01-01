import pytest
from pydantic import ValidationError

from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    ErrorKind,
    Message,
    ProviderError,
    TextDelta,
    Usage,
    replace_broken_characters,
)

MARKER = "private-customer-text"


def test_printing_never_shows_customer_text() -> None:
    usage = Usage(input_tokens=1, output_tokens=1)
    request = CompletionRequest(
        model="m",
        system=MARKER,
        messages=(Message(role="user", content=MARKER),),
        max_tokens=10,
    )
    response = CompletionResponse(text=MARKER, model="m", finish_reason="stop", usage=usage)
    for item in (request, response, TextDelta(text=MARKER)):
        assert MARKER not in repr(item)
        assert MARKER not in str(item)


def test_validation_errors_do_not_quote_the_input() -> None:
    with pytest.raises(ValidationError) as error:
        Message.model_validate({"role": MARKER, "content": "x"})
    assert MARKER not in str(error.value)


def test_a_request_needs_a_message() -> None:
    with pytest.raises(ValidationError):
        CompletionRequest(model="m", messages=(), max_tokens=10)


def test_cache_tokens_are_part_of_the_input() -> None:
    with pytest.raises(ValidationError):
        Usage(input_tokens=5, cached_input_tokens=3, cache_write_input_tokens=3, output_tokens=0)


@pytest.mark.parametrize(
    ("kind", "retryable"),
    [
        ("rate_limited", True),
        ("timeout", True),
        ("unavailable", True),
        ("invalid_request", False),
        ("authentication", False),
        ("out_of_credit", False),
        ("unknown", False),
    ],
)
def test_only_temporary_errors_are_retryable(kind: ErrorKind, retryable: bool) -> None:
    assert ProviderError("fake", kind).retryable is retryable


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hi \N{WAVING HAND SIGN}", "Hi \N{WAVING HAND SIGN}"),
        ("\ud83d" + "\udc4b", "\N{WAVING HAND SIGN}"),  # two pieces of a stream, put together
        ("\ud83d!", "\N{REPLACEMENT CHARACTER}!"),
        ("", ""),
    ],
)
def test_only_lone_halves_of_a_character_are_replaced(text: str, expected: str) -> None:
    assert replace_broken_characters(text) == expected
