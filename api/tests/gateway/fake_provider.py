"""A provider without a network. Tests decide in advance how each call ends."""

import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass

from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    ProviderError,
    StreamEnd,
    StreamEvent,
    TextDelta,
)


@dataclass(frozen=True)
class BrokenStream:
    """Sends these pieces and then fails."""

    pieces: tuple[str, ...]
    error: ProviderError


Outcome = CompletionResponse | ProviderError | BrokenStream


class FakeProvider:
    name = "fake"

    def __init__(self, *outcomes: Outcome) -> None:
        """One outcome per call, in order. A call too many fails the test."""
        self.outcomes = list(outcomes)
        self.requests: list[CompletionRequest] = []
        self.closed_streams = 0

    def next_outcome(self, request: CompletionRequest) -> Outcome:
        self.requests.append(request)
        assert self.outcomes, "the fake provider was called more often than the test expected"
        return self.outcomes.pop(0)

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        outcome = self.next_outcome(request)
        assert not isinstance(outcome, BrokenStream), "use BrokenStream only with stream()"
        if isinstance(outcome, ProviderError):
            raise outcome
        return outcome

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        outcome = self.next_outcome(request)
        try:
            if isinstance(outcome, ProviderError):
                raise outcome
            if isinstance(outcome, BrokenStream):
                for piece in outcome.pieces:
                    yield TextDelta(text=piece)
                raise outcome.error
            for word in re.findall(r"\S+\s*", outcome.text):  # keep spaces, as providers do
                yield TextDelta(text=word)
            yield StreamEnd(
                model=outcome.model, finish_reason=outcome.finish_reason, usage=outcome.usage
            )
        finally:
            self.closed_streams += 1
