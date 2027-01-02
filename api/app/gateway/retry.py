"""Tries a failed LLM call again when that can help."""

import asyncio
import logging
import random
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field

from app.gateway.providers.base import Provider
from app.gateway.types import CompletionRequest, CompletionResponse, ProviderError, StreamEvent

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
FIRST_DELAY = 1.0  # seconds, doubled after every failure
# No attempt starts later than this. Somebody is waiting, and a slow attempt can take minutes.
LAST_START = 60.0


@dataclass
class Retrier:
    """Use a new one for every call. Afterwards, attempts tells how often we tried."""

    # Tests replace these, so that they neither wait nor depend on chance.
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    random: Callable[[], float] = random.random
    clock: Callable[[], float] = time.monotonic
    attempts: int = 0
    may_be_charged: bool = False  # for at least one failed attempt
    started_at: float = field(init=False)

    def __post_init__(self) -> None:
        self.started_at = self.clock()

    async def complete(self, provider: Provider, request: CompletionRequest) -> CompletionResponse:
        while True:
            self.attempts += 1
            try:
                return await provider.complete(request)
            except ProviderError as error:
                await self.wait_or_give_up(error)

    async def stream(
        self, provider: Provider, request: CompletionRequest
    ) -> AsyncGenerator[StreamEvent]:
        """Retry only while nothing has been sent on. After that, the reader would see the
        beginning of the answer twice."""
        while True:
            self.attempts += 1
            sent = False
            try:
                # aclosing ends the connection at once when our reader leaves.
                async with aclosing(provider.stream(request)) as events:
                    async for event in events:
                        sent = True
                        yield event
                return
            except ProviderError as error:
                if sent:
                    raise
                await self.wait_or_give_up(error)

    async def wait_or_give_up(self, error: ProviderError) -> None:
        self.may_be_charged = self.may_be_charged or error.may_be_charged
        delay = self.delay(error)
        too_late = self.clock() - self.started_at + delay > LAST_START
        if not error.retryable or self.attempts >= MAX_ATTEMPTS or too_late:
            raise error
        logger.warning("LLM call failed, trying again in %.1f s: %s", delay, error)
        await self.sleep(delay)

    def delay(self, error: ProviderError) -> float:
        """A random time up to a limit that doubles. Without chance, all callers that failed
        together would also come back together, and overload the provider again."""
        limit = FIRST_DELAY * 2.0 ** (self.attempts - 1)
        # When the provider names a time, earlier attempts are sure to fail.
        return (error.retry_after or 0) + self.random() * limit
