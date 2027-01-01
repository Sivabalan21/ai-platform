"""The interface works, and the fake that later tests rely on behaves like a real provider."""

import pytest

from app.gateway.providers.base import Provider
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    Message,
    ProviderError,
    StreamEnd,
    StreamEvent,
    TextDelta,
    Usage,
)
from tests.gateway.fake_provider import BrokenStream, FakeProvider

REQUEST = CompletionRequest(
    model="fake-model", messages=(Message(role="user", content="Hi"),), max_tokens=10
)
ANSWER = CompletionResponse(
    text="Hello there",
    model="fake-model",
    finish_reason="stop",
    usage=Usage(input_tokens=3, output_tokens=2),
)


async def test_complete_returns_the_answer() -> None:
    fake = FakeProvider(ANSWER)
    provider: Provider = fake
    assert await provider.complete(REQUEST) == ANSWER
    assert fake.requests == [REQUEST]


async def test_stream_sends_pieces_and_then_the_usage() -> None:
    provider: Provider = FakeProvider(ANSWER)
    events = [event async for event in provider.stream(REQUEST)]
    assert events == [
        TextDelta(text="Hello "),
        TextDelta(text="there"),
        StreamEnd(model="fake-model", finish_reason="stop", usage=ANSWER.usage),
    ]


async def test_outcomes_are_used_in_order() -> None:
    provider: Provider = FakeProvider(ProviderError("fake", "rate_limited", 429), ANSWER)
    with pytest.raises(ProviderError):
        await provider.complete(REQUEST)
    assert await provider.complete(REQUEST) == ANSWER


async def test_stream_can_fail_in_the_middle() -> None:
    error = ProviderError("fake", "unavailable", 503)
    provider: Provider = FakeProvider(BrokenStream(("Hel",), error))
    events: list[StreamEvent] = []
    with pytest.raises(ProviderError) as raised:
        async for event in provider.stream(REQUEST):
            events.append(event)
    assert raised.value is error
    assert events == [TextDelta(text="Hel")]


async def test_stream_can_be_closed_early() -> None:
    fake = FakeProvider(ANSWER)
    provider: Provider = fake
    stream = provider.stream(REQUEST)
    await anext(stream)
    await stream.aclose()
    assert fake.closed_streams == 1
