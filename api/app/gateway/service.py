"""The gateway: the one place where features call a model."""

import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field

from opentelemetry.trace import NoOpTracer, Tracer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.gateway.calls import CallContent, Caller, FinishedCall, Status
from app.gateway.cost import cost_usd
from app.gateway.guard import Guard, Reservation, TenantGuard
from app.gateway.ledger import Ledger
from app.gateway.providers.base import Provider
from app.gateway.providers.connect import open_providers
from app.gateway.registry import Model, get_model
from app.gateway.retry import Retrier
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    ErrorKind,
    ProviderError,
    StreamEnd,
    StreamEvent,
    Usage,
)
from app.llmops.tracing import CallTrace, open_tracer


class ProviderOffError(Exception):
    """The model is in our list, but its provider has no key or address in the settings."""


@dataclass
class RunningCall:
    """What we learn while a call runs."""

    clock: Callable[[], float]
    retrier: Retrier
    trace: CallTrace
    started_at: float = field(init=False)
    # Stays like this only when the call ends without an answer or an error: the user left.
    status: Status = "cancelled"
    error_kind: ErrorKind | None = None
    is_free: bool = False  # it failed, and no attempt can have cost anything
    usage: Usage | None = None
    first_text_at: float | None = None
    ended_at: float | None = None
    answer: list[str] = field(default_factory=list, repr=False)  # for the trace

    def __post_init__(self) -> None:
        self.started_at = self.clock()

    def keep_for_trace(self, text: str) -> None:
        if self.trace.is_on:
            self.answer.append(text)

    def text_arrived(self, text: str) -> None:
        self.keep_for_trace(text)
        if self.first_text_at is None:
            self.first_text_at = self.clock()

    def succeeded(self, usage: Usage) -> None:
        self.status, self.usage, self.ended_at = "succeeded", usage, self.clock()

    def failed(self, kind: ErrorKind, *, is_free: bool = False) -> None:
        # A mistake in the reader's code after the last event does not undo the success.
        if self.status != "succeeded":
            self.status, self.error_kind, self.is_free = "failed", kind, is_free

    def used(self, estimate: Usage) -> Usage:
        """What to count against the limits and the budget. When nobody told us, we assume the
        worst: otherwise somebody could cancel every answer and never reach a limit. But an outage
        of the provider must not use up a budget."""
        if self.usage is not None:
            return self.usage
        if self.is_free and self.first_text_at is None:
            return Usage(input_tokens=0, output_tokens=0)
        return estimate

    def finished(self, caller: Caller, name: str, model: Model, estimate: Usage) -> FinishedCall:
        ended_at = self.clock() if self.ended_at is None else self.ended_at
        return FinishedCall(
            caller=caller,
            provider=model.provider,
            model=name,
            status=self.status,
            error_kind=self.error_kind,
            attempts=self.retrier.attempts,
            usage=self.usage,
            cost_usd=None if self.usage is None else cost_usd(model, self.usage),
            latency_ms=self.ms_until(ended_at),
            ttft_ms=None if self.first_text_at is None else self.ms_until(self.first_text_at),
            trace_id=self.trace.trace_id,
            estimated_cost_usd=(
                cost_usd(model, self.used(estimate)) if self.usage is None else None
            ),
        )

    def ms_until(self, moment: float) -> int:
        return round((moment - self.started_at) * 1000)


class Gateway:
    def __init__(
        self,
        providers: Mapping[str, Provider],
        ledger: Ledger,
        guard: Guard,
        new_retrier: Callable[[], Retrier] = Retrier,
        clock: Callable[[], float] = time.monotonic,
        tracer: Tracer | None = None,
    ) -> None:
        self.providers = providers
        self.ledger = ledger
        self.guard = guard
        self.new_retrier = new_retrier
        self.clock = clock
        self.tracer = tracer or NoOpTracer()

    def find(self, name: str) -> tuple[Model, Provider]:
        """Raises before anything is sent, so there is nothing to record yet."""
        model = get_model(name)
        if model.provider not in self.providers:
            raise ProviderOffError
        return model, self.providers[model.provider]

    async def complete(self, caller: Caller, request: CompletionRequest) -> CompletionResponse:
        model, provider = self.find(request.model)
        reservation = await self.guard.admit(caller, request, model)
        async with self.recorded(caller, request, model, reservation) as call:
            response = await call.retrier.complete(provider, request)
            call.keep_for_trace(response.text)
            call.succeeded(response.usage)
            return response

    async def stream(
        self, caller: Caller, request: CompletionRequest
    ) -> AsyncGenerator[StreamEvent]:
        """Close it with aclosing() when you may stop early. That ends the provider's work too."""
        model, provider = self.find(request.model)
        reservation = await self.guard.admit(caller, request, model)
        async with (
            self.recorded(caller, request, model, reservation) as call,
            aclosing(call.retrier.stream(provider, request)) as events,
        ):
            async for event in events:
                if isinstance(event, StreamEnd):
                    call.succeeded(event.usage)
                else:
                    call.text_arrived(event.text)
                yield event

    @asynccontextmanager
    async def recorded(
        self, caller: Caller, request: CompletionRequest, model: Model, reservation: Reservation
    ) -> AsyncIterator[RunningCall]:
        """Add one row to the ledger, send one trace and settle the limits, however it ends."""
        call = RunningCall(self.clock, self.new_retrier(), CallTrace(self.tracer))
        with self.ledger.expect_row():
            try:
                yield call
            except ProviderError as error:
                call.failed(error.kind, is_free=not call.retrier.may_be_charged)
                raise
            except Exception:
                call.failed("unknown")
                raise
            finally:
                content = CallContent(
                    system=request.system,
                    messages=request.messages,
                    answer="".join(call.answer) or None,
                )
                await self.ledger.record(
                    call.finished(caller, request.model, model, reservation.estimate),
                    content,
                    call.trace,
                )
                # Last, because a cancelled request may never get here. That does no harm: its
                # usage is unknown, so there is nothing to give back.
                await self.guard.settle(reservation, call.used(reservation.estimate))


@asynccontextmanager
async def open_gateway(
    settings: Settings, engine: AsyncEngine, redis: Redis
) -> AsyncIterator[Gateway]:
    async with open_tracer(settings) as tracer, open_providers(settings) as providers:
        ledger = Ledger(engine, settings.trace_content_mode)
        try:
            yield Gateway(providers, ledger, TenantGuard(engine, redis, settings), tracer=tracer)
        finally:
            await ledger.finish()
