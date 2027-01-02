"""Token buckets in Redis, shared by all API servers.

A bucket holds up to one minute's worth of tokens and refills all the time. A quiet caller can send
a short burst, but nobody gets more than the limit for long.
"""

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

SCRIPT = Path(__file__).with_name("take_tokens.lua").read_text(encoding="utf-8")
REDIS_LIMIT = 1.0  # seconds. Every request waits for this.


@dataclass(frozen=True)
class Take:
    """An amount to take from one bucket."""

    key: str
    per_minute: int  # also the most that the bucket can hold
    amount: int = 1


class RateLimitedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"try again in {retry_after} s")
        self.retry_after = retry_after  # whole seconds, as the Retry-After header wants it


class TooLargeForLimitError(Exception):
    """More than a full bucket, so waiting would never help."""


class LimitsUnavailableError(Exception):
    """Redis did not answer. The caller decides whether to go on without a limit."""


class Buckets:
    def __init__(self, redis: Redis) -> None:
        # Sends only the hash of the script, and the whole text when Redis does not know it yet.
        self.script = redis.register_script(SCRIPT)

    async def take(self, takes: Sequence[Take]) -> None:
        """Take from all of the buckets, or raise and take nothing."""
        if any(take.amount > take.per_minute for take in takes):
            raise TooLargeForLimitError
        wait_ms = await self.run("take", takes)
        if wait_ms > 0:
            raise RateLimitedError(math.ceil(wait_ms / 1000))

    async def settle(self, takes: Sequence[Take]) -> None:
        """Correct an earlier take. A negative amount gives tokens back."""
        await self.run("settle", takes)

    async def run(self, mode: Literal["take", "settle"], takes: Sequence[Take]) -> int:
        numbers = [number for take in takes for number in (take.per_minute, take.amount)]
        try:
            async with asyncio.timeout(REDIS_LIMIT):
                return int(await self.script([take.key for take in takes], [mode, *numbers]))
        except (RedisError, OSError, TimeoutError) as error:
            raise LimitsUnavailableError from error
