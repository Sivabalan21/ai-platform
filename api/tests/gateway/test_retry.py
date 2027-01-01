import logging
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

import pytest

from app.gateway.retry import LAST_START, MAX_ATTEMPTS, Retrier
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    ErrorKind,
    Message,
    ProviderError,
    StreamEnd,
    StreamEvent,
    TextDelta,
    Usage,
)
from tests.gateway.fake_provider import BrokenStream, FakeProvider, Outcome

MARKER = "private-customer-text"
REQUEST = CompletionRequest(
    model="fake-model", messages=(Message(role="user", content=MARKER),), max_tokens=10
)
ANSWER = CompletionResponse(
    text="Hello there",
    model="fake-model",
    finish_reason="stop",
    usage=Usage(input_tokens=3, output_tokens=2),
)
BUSY = ProviderError("fake", "rate_limited", 429)


@dataclass
class Time:
    """A clock that moves only when somebody sleeps."""

    now: float = 0
    slept: list[float] = field(default_factory=list)

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def time() -> Time:
    return Time()


@pytest.fixture
def retrier(time: Time) -> Retrier:
    """Always waits the longest time that chance allows."""
    return Retrier(sleep=time.sleep, random=lambda: 1.0, clock=lambda: time.now)


async def run(retrier: Retrier, provider: FakeProvider, *, stream: bool) -> str:
    """The text of the answer, however it arrives."""
    if not stream:
        return (await retrier.complete(provider, REQUEST)).text
    events = [event async for event in retrier.stream(provider, REQUEST)]
    assert isinstance(events[-1], StreamEnd)
    return "".join(event.text for event in events if isinstance(event, TextDelta))


both_ways = pytest.mark.parametrize("stream", [False, True], ids=["complete", "stream"])


@both_ways
async def test_success_needs_one_attempt(retrier: Retrier, time: Time, stream: bool) -> None:
    assert await run(retrier, FakeProvider(ANSWER), stream=stream) == "Hello there"
    assert (retrier.attempts, time.slept) == (1, [])


@both_ways
@pytest.mark.parametrize("kind", ["rate_limited", "timeout", "unavailable"])
async def test_temporary_errors_are_retried(
    retrier: Retrier, kind: ErrorKind, stream: bool
) -> None:
    provider = FakeProvider(ProviderError("fake", kind), ANSWER)
    assert await run(retrier, provider, stream=stream) == "Hello there"
    assert retrier.attempts == 2
    assert provider.requests == [REQUEST, REQUEST]


@both_ways
@pytest.mark.parametrize("kind", ["invalid_request", "authentication", "out_of_credit", "unknown"])
async def test_other_errors_are_not_retried(
    retrier: Retrier, time: Time, kind: ErrorKind, stream: bool
) -> None:
    with pytest.raises(ProviderError) as raised:
        await run(retrier, FakeProvider(ProviderError("fake", kind)), stream=stream)
    assert raised.value.kind == kind
    assert (retrier.attempts, time.slept) == (1, [])


@both_ways
async def test_it_gives_up_after_the_last_attempt(
    retrier: Retrier, time: Time, stream: bool
) -> None:
    failures: list[Outcome] = [BUSY] * MAX_ATTEMPTS
    with pytest.raises(ProviderError):
        await run(retrier, FakeProvider(*failures), stream=stream)
    assert retrier.attempts == MAX_ATTEMPTS
    assert time.slept == [1, 2]  # doubles, and no wait after the last failure


async def test_stream_is_not_retried_after_the_first_text(retrier: Retrier) -> None:
    provider = FakeProvider(BrokenStream(("Hel",), BUSY), ANSWER)
    events: list[StreamEvent] = []
    with pytest.raises(ProviderError):
        async for event in retrier.stream(provider, REQUEST):
            events.append(event)
    assert events == [TextDelta(text="Hel")]
    assert retrier.attempts == 1


async def test_leaving_early_closes_the_stream_of_the_provider(retrier: Retrier) -> None:
    provider = FakeProvider(ANSWER)
    events: AsyncGenerator[StreamEvent] = retrier.stream(provider, REQUEST)
    await anext(events)
    await events.aclose()
    assert provider.closed_streams == 1


async def test_chance_shortens_the_wait(time: Time) -> None:
    retrier = Retrier(sleep=time.sleep, random=lambda: 0.25, clock=lambda: time.now)
    await retrier.complete(FakeProvider(BUSY, BUSY, ANSWER), REQUEST)
    assert time.slept == [0.25, 0.5]


async def test_never_earlier_than_the_provider_asks(retrier: Retrier, time: Time) -> None:
    busy = ProviderError("fake", "rate_limited", 429, retry_after=7)
    await retrier.complete(FakeProvider(busy, ANSWER), REQUEST)
    assert time.slept == [8]


async def test_no_retry_when_the_provider_asks_for_too_long(retrier: Retrier, time: Time) -> None:
    busy = ProviderError("fake", "rate_limited", 429, retry_after=LAST_START)
    with pytest.raises(ProviderError):
        await retrier.complete(FakeProvider(busy), REQUEST)
    assert time.slept == []


async def test_no_retry_after_a_very_slow_attempt(retrier: Retrier, time: Time) -> None:
    """Otherwise three timeouts of five minutes would keep somebody waiting for 15 minutes."""
    time.now = LAST_START
    with pytest.raises(ProviderError):
        await retrier.complete(FakeProvider(ProviderError("fake", "timeout")), REQUEST)
    assert (retrier.attempts, time.slept) == (1, [])


async def test_the_log_names_the_error_but_not_the_prompt(
    retrier: Retrier, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        await retrier.complete(FakeProvider(BUSY, ANSWER), REQUEST)
    assert "rate_limited" in caplog.text
    assert MARKER not in caplog.text
