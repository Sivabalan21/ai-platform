"""Writes finished calls to the usage ledger."""

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.gateway.models import LlmCall
from app.gateway.types import ErrorKind, Usage
from app.tenancy.current_org import set_current_org

logger = logging.getLogger(__name__)

WRITE_LIMIT = 5.0  # seconds. The user is waiting for an answer that is already there.
FINISH_LIMIT = 10.0  # seconds, when the server stops

# Every part of the product that calls a model, so that costs can be split by feature.
Feature = Literal["gateway_test"]
Status = Literal["succeeded", "failed", "cancelled"]


@dataclass(frozen=True)
class Caller:
    """Who pays for the call, and what it is for."""

    org_id: UUID
    user_id: UUID | None  # None for work that nobody asked for directly, such as a nightly job
    feature: Feature


@dataclass(frozen=True)
class FinishedCall:
    caller: Caller
    provider: str
    model: str
    status: Status
    error_kind: ErrorKind | None
    attempts: int
    usage: Usage | None
    cost_usd: Decimal | None
    latency_ms: int
    ttft_ms: int | None


class Ledger:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.writes: set[asyncio.Task[None]] = set()
        self.running_calls = 0  # each of them will still write a row

    @contextmanager
    def expect_row(self) -> Iterator[None]:
        """Around a whole call, so that finish() knows about it before it writes."""
        self.running_calls += 1
        try:
            yield
        finally:
            self.running_calls -= 1

    async def record(self, call: FinishedCall) -> None:
        """Write in a task of its own, which goes on when the request is cancelled.

        A user who leaves early cancels everything that the request still waits for. Without this,
        exactly those calls would be missing from the ledger.
        """
        task = asyncio.create_task(self.write(call))
        self.writes.add(task)  # asyncio itself does not keep a running task alive
        task.add_done_callback(self.writes.discard)
        await asyncio.shield(task)

    async def write(self, call: FinishedCall) -> None:
        """Never raises: the answer is already paid for, so the user should still get it."""
        usage = call.usage
        try:
            # Not open_tenant_session, which refuses people who were removed from the organization.
            # If that happens during a call, the organization still has to pay for it.
            async with asyncio.timeout(WRITE_LIMIT), self.engine.begin() as connection:
                await set_current_org(connection, call.caller.org_id)
                await connection.execute(
                    insert(LlmCall).values(
                        org_id=call.caller.org_id,
                        user_id=call.caller.user_id,
                        feature=call.caller.feature,
                        provider=call.provider,
                        model=call.model,
                        status=call.status,
                        error_kind=call.error_kind,
                        attempts=call.attempts,
                        input_tokens=usage and usage.input_tokens,
                        cached_input_tokens=usage and usage.cached_input_tokens,
                        cache_write_input_tokens=usage and usage.cache_write_input_tokens,
                        output_tokens=usage and usage.output_tokens,
                        cost_usd=call.cost_usd,
                        latency_ms=call.latency_ms,
                        ttft_ms=call.ttft_ms,
                    )
                )
        except asyncio.CancelledError:
            logger.error("LLM call is missing from the ledger: %s", call)
            raise
        except Exception:
            # The numbers are in the log, so that the row can still be added by hand.
            logger.exception("LLM call is missing from the ledger: %s", call)

    async def finish(self) -> None:
        """Wait for the last rows before the database connections close.

        A server that is told to stop cancels its requests without waiting for them. So some calls
        may still be ending, and have not started to write.
        """
        try:
            async with asyncio.timeout(FINISH_LIMIT):
                while self.running_calls or self.writes:  # noqa: ASYNC110  (two things to wait for)
                    await asyncio.sleep(0.01)
        except TimeoutError:
            logger.error(
                "Stopped with %d LLM calls and %d ledger rows unfinished",
                self.running_calls,
                len(self.writes),
            )
