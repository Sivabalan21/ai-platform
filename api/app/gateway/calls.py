"""What we know about one LLM call. The ledger, traces and logs all start from this."""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal
from uuid import UUID

from app.gateway.types import ErrorKind, Message, Usage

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
    """Facts only, never the prompt or the answer."""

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
    trace_id: str | None = None
    # The most that it can have cost, when the real cost is unknown
    estimated_cost_usd: Decimal | None = None


@dataclass(frozen=True)
class CallContent:
    """Customer text. Kept apart from the facts, so that nobody passes it on by accident."""

    system: str | None = field(repr=False)
    messages: tuple[Message, ...]  # a message hides its own text
    answer: str | None = field(repr=False)
