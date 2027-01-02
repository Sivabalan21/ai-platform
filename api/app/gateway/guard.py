"""Decides whether an organization may make another LLM call."""

import logging
from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.gateway.calls import Caller
from app.gateway.types import CompletionRequest, Usage
from app.limits.buckets import Buckets, LimitsUnavailableError, Take
from app.tenancy.current_org import set_current_org
from app.tenancy.models import Organization

logger = logging.getLogger(__name__)

BYTES_PER_TOKEN = 3
TOKENS_PER_MESSAGE = 10  # marks that the provider adds around every message


def estimate_usage(request: CompletionRequest) -> Usage:
    """The most that we expect this call to use. Only the provider can count exactly.

    English has about four bytes per token and other languages have fewer, so three is careful.
    """
    texts = [message.content for message in request.messages]
    if request.system is not None:
        texts.append(request.system)
    size = sum(len(text.encode("utf-8", "replace")) for text in texts)
    return Usage(
        input_tokens=size // BYTES_PER_TOKEN + 1 + TOKENS_PER_MESSAGE * len(texts),
        output_tokens=request.max_tokens,
    )


def total_tokens(usage: Usage) -> int:
    return usage.input_tokens + usage.output_tokens


@dataclass(frozen=True)
class Reservation:
    """What we took from the organization's buckets before the call."""

    estimate: Usage
    tokens: Take


class Guard(Protocol):
    async def admit(self, caller: Caller, request: CompletionRequest) -> Reservation:
        """Raise when the call may not be made."""
        ...

    async def settle(self, reservation: Reservation, used: Usage) -> None:
        """Replace the estimate with what the call really used. Never raises."""
        ...


@dataclass(frozen=True)
class CallLimits:
    requests_per_minute: int
    tokens_per_minute: int


class TenantGuard:
    def __init__(self, engine: AsyncEngine, redis: Redis, settings: Settings) -> None:
        self.engine = engine
        self.buckets = Buckets(redis)
        self.defaults = CallLimits(
            requests_per_minute=settings.llm_requests_per_minute,
            tokens_per_minute=settings.llm_tokens_per_minute,
        )

    async def limits_of(self, org_id: UUID) -> CallLimits:
        """The organization's own limits, or the defaults where it has none."""
        query = select(
            Organization.llm_requests_per_minute, Organization.llm_tokens_per_minute
        ).where(Organization.id == org_id)
        async with self.engine.begin() as connection:
            await set_current_org(connection, org_id)
            row = (await connection.execute(query)).one()
        return CallLimits(
            requests_per_minute=row.llm_requests_per_minute or self.defaults.requests_per_minute,
            tokens_per_minute=row.llm_tokens_per_minute or self.defaults.tokens_per_minute,
        )

    async def admit(self, caller: Caller, request: CompletionRequest) -> Reservation:
        """Nobody knows the length of an answer in advance. So we take the most it can be, and
        settle() gives back the rest. Otherwise many long answers could start at the same time."""
        limits = await self.limits_of(caller.org_id)
        estimate = estimate_usage(request)
        tokens = Take(
            f"limit:llm-tokens:{caller.org_id}", limits.tokens_per_minute, total_tokens(estimate)
        )
        requests = Take(f"limit:llm-requests:{caller.org_id}", limits.requests_per_minute)
        await self.buckets.take([requests, tokens])
        return Reservation(estimate, tokens)

    async def settle(self, reservation: Reservation, used: Usage) -> None:
        difference = total_tokens(used) - reservation.tokens.amount
        if difference == 0:
            return
        try:
            await self.buckets.settle([replace(reservation.tokens, amount=difference)])
        except LimitsUnavailableError:
            # The bucket refills within a minute anyway.
            logger.warning("Could not settle the token limit of an LLM call")
