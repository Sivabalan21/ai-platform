"""What every provider adapter must offer."""

from collections.abc import AsyncGenerator
from typing import Protocol

from app.gateway.types import CompletionRequest, CompletionResponse, StreamEvent


class Provider(Protocol):
    """Adapters translate and nothing else. Retries, costs and records belong to the gateway.

    Both methods raise only ProviderError when the call fails.
    """

    @property
    def name(self) -> str: ...

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        """Wait for the whole answer."""
        ...

    def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        """Yield any number of TextDelta, then exactly one StreamEnd.

        It is a generator, not just an iterator, so that the gateway can close it. That ends the
        connection, and with it the cost, when the user leaves in the middle of an answer.
        """
        ...
