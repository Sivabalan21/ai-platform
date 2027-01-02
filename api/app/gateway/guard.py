"""Decides whether an organization may make another LLM call."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.gateway.budget import (
    Budget,
    BudgetExceededError,
    NoBudgetError,
    month_start,
    next_month_start,
    spent,
)
from app.gateway.calls import Caller
from app.gateway.cost import cost_usd
from app.gateway.models import LlmCall
from app.gateway.registry import Model
from app.gateway.types import CompletionRequest, Usage
from app.limits.buckets import REDIS_LIMIT, Buckets, LimitsUnavailableError, Take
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
    async def admit(self, caller: Caller, request: CompletionRequest, model: Model) -> Reservation:
        """Raise when the call may not be made."""
        ...

    async def settle(self, reservation: Reservation, used: Usage) -> None:
        """Replace the estimate with what the call really used. Never raises."""
        ...


@dataclass(frozen=True)
class CallLimits:
    requests_per_minute: int
    tokens_per_minute: int
    budget: Budget


class TenantGuard:
    def __init__(
        self,
        engine: AsyncEngine,
        redis: Redis,
        settings: Settings,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.engine = engine
        self.redis = redis
        self.buckets = Buckets(redis)
        self.settings = settings
        self.now = now

    async def limits_of(self, org_id: UUID) -> CallLimits:
        """The organization's own limits, or the defaults where it has none."""
        spent_this_month = (
            select(spent())
            .where(LlmCall.org_id == org_id, LlmCall.created_at >= month_start(self.now()))
            .scalar_subquery()
        )
        query = select(
            Organization.llm_requests_per_minute,
            Organization.llm_tokens_per_minute,
            Organization.monthly_budget_usd,
            spent_this_month.label("spent_usd"),
        ).where(Organization.id == org_id)
        async with self.engine.begin() as connection:
            await set_current_org(connection, org_id)
            row = (await connection.execute(query)).one()
        # A budget of 0 is a real choice, so "or" would be wrong for it.
        own_budget = row.monthly_budget_usd
        return CallLimits(
            row.llm_requests_per_minute or self.settings.llm_requests_per_minute,
            row.llm_tokens_per_minute or self.settings.llm_tokens_per_minute,
            Budget(
                self.settings.monthly_budget_usd if own_budget is None else own_budget,
                row.spent_usd,
            ),
        )

    async def admit(self, caller: Caller, request: CompletionRequest, model: Model) -> Reservation:
        """Nobody knows the length of an answer in advance. So we take the most it can be, and
        settle() gives back the rest. Otherwise many long answers could start at the same time."""
        limits = await self.limits_of(caller.org_id)
        estimate = estimate_usage(request)
        # Calls that are running now are not in the ledger yet, so the total can end a little above
        # the budget. The limit of tokens per minute keeps that small. Free models always work.
        if limits.budget.status == "blocked" and cost_usd(model, estimate) > 0:
            if limits.budget.limit_usd == 0:
                raise NoBudgetError
            raise BudgetExceededError(next_month_start(self.now()))
        tokens = Take(
            f"limit:llm-tokens:{caller.org_id}", limits.tokens_per_minute, total_tokens(estimate)
        )
        requests = Take(f"limit:llm-requests:{caller.org_id}", limits.requests_per_minute)
        await self.buckets.take([requests, tokens])
        if limits.budget.status == "warning":
            await self.warn_once(caller.org_id, limits.budget)
        return Reservation(estimate, tokens)

    async def warn_once(self, org_id: UUID, budget: Budget) -> None:
        """One line per month and budget, not one per call."""
        key = f"budget-warning:{org_id}:{month_start(self.now()):%Y-%m}:{budget.limit_usd}"
        try:
            async with asyncio.timeout(REDIS_LIMIT):
                is_first = await self.redis.set(key, 1, nx=True, ex=timedelta(days=32))
        except (RedisError, OSError, TimeoutError):
            is_first = True  # twice is better than never
        if is_first:
            logger.warning(
                "Organization %s has used %s of its monthly budget of %s USD",
                org_id,
                format(budget.spent_usd, "f"),
                format(budget.limit_usd, "f"),
            )

    async def settle(self, reservation: Reservation, used: Usage) -> None:
        difference = total_tokens(used) - reservation.tokens.amount
        if difference == 0:
            return
        try:
            await self.buckets.settle([replace(reservation.tokens, amount=difference)])
        except LimitsUnavailableError:
            # The bucket refills within a minute anyway.
            logger.warning("Could not settle the token limit of an LLM call")
