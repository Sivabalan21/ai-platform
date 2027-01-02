"""The gateway with a fake provider and a real ledger (needs `make up`)."""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.gateway.calls import Caller
from app.gateway.guard import estimate_usage
from app.gateway.ledger import Ledger
from app.gateway.models import LlmCall
from app.gateway.providers.base import Provider
from app.gateway.registry import UnknownModelError
from app.gateway.retry import Retrier
from app.gateway.service import Gateway, ProviderOffError
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    Message,
    ProviderError,
    StreamEnd,
    StreamEvent,
    Usage,
)
from app.tenancy.current_org import set_current_org
from tests.gateway.fake_guard import OpenGuard
from tests.gateway.fake_provider import BrokenStream, FakeProvider
from tests.tenancy.helpers import Tenants, query

MARKER = "private-customer-text"
REQUEST = CompletionRequest(
    model="claude-haiku-5-5", messages=(Message(role="user", content=MARKER),), max_tokens=10
)
USAGE = Usage(
    input_tokens=1_000, cached_input_tokens=600, cache_write_input_tokens=300, output_tokens=500
)
# 100 x 0.10 + 600 x 0.01 + 300 x 0.125 + 500 x 0.50 = 303.5 per million
COST = Decimal("0.0003035")
# What REQUEST can cost at most: 18 input tokens x 0.10 + 10 output tokens x 0.50, per million
ESTIMATED_COST = Decimal("0.0000068")
ANSWER = CompletionResponse(
    text=f"Hello {MARKER}", model="claude-exact", finish_reason="stop", usage=USAGE
)
BUSY = ProviderError("fake", "rate_limited", 429)


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


class SlowProvider(FakeProvider):
    """One second passes before every event."""

    def __init__(self, clock: Clock, answer: CompletionResponse) -> None:
        super().__init__(answer)
        self.clock = clock

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        async for event in super().stream(request):
            self.clock.now += 1
            yield event


class HangingProvider(FakeProvider):
    """Never answers."""

    def __init__(self) -> None:
        super().__init__()
        self.called = asyncio.Event()

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        self.called.set()
        await asyncio.Event().wait()
        raise AssertionError


@pytest.fixture
async def engine(tenants: Tenants) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(tenants.app_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def caller(tenants: Tenants) -> Caller:
    members = f"SELECT user_id FROM memberships WHERE org_id = '{tenants.org_a}'"  # noqa: S608
    [user_id, *_] = await query(tenants.admin_url, members)
    return Caller(tenants.org_a, UUID(str(user_id)), "gateway_test")


async def no_sleep(seconds: float) -> None:
    pass


def gateway_with(engine: AsyncEngine, provider: Provider, clock: Clock | None = None) -> Gateway:
    return Gateway(
        {"anthropic": provider},
        Ledger(engine),
        OpenGuard(),
        new_retrier=lambda: Retrier(sleep=no_sleep),
        clock=clock or Clock(),
    )


async def rows(engine: AsyncEngine, org_id: UUID) -> list[LlmCall]:
    async with engine.begin() as connection:
        await set_current_org(connection, org_id)
        return [LlmCall(**row) for row in (await connection.execute(select(LlmCall))).mappings()]


async def only_row(engine: AsyncEngine, org_id: UUID) -> LlmCall:
    [row] = await rows(engine, org_id)
    return row


async def test_complete_is_recorded(engine: AsyncEngine, caller: Caller) -> None:
    response = await gateway_with(engine, FakeProvider(ANSWER)).complete(caller, REQUEST)

    assert response == ANSWER
    row = await only_row(engine, caller.org_id)
    assert (row.org_id, row.user_id, row.feature) == (caller.org_id, caller.user_id, "gateway_test")
    assert (row.provider, row.model) == ("anthropic", "claude-haiku-5-5")
    assert (row.status, row.error_kind, row.attempts) == ("succeeded", None, 1)
    assert row.input_tokens == USAGE.input_tokens
    assert row.cached_input_tokens == USAGE.cached_input_tokens
    assert row.cache_write_input_tokens == USAGE.cache_write_input_tokens
    assert row.output_tokens == USAGE.output_tokens
    assert row.cost_usd == COST
    assert row.ttft_ms is None
    assert MARKER not in str(vars(row))


async def test_stream_is_recorded_with_time_to_first_text(
    engine: AsyncEngine, caller: Caller
) -> None:
    clock = Clock()
    gateway = gateway_with(engine, SlowProvider(clock, ANSWER), clock)
    events = [event async for event in gateway.stream(caller, REQUEST)]

    assert isinstance(events[-1], StreamEnd)
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.cost_usd) == ("succeeded", COST)
    assert (row.ttft_ms, row.latency_ms) == (1000, 3000)  # two words, then the end


async def test_retries_make_one_row(engine: AsyncEngine, caller: Caller) -> None:
    await gateway_with(engine, FakeProvider(BUSY, ANSWER)).complete(caller, REQUEST)
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.attempts) == ("succeeded", 2)


async def test_failure_is_recorded_with_unknown_cost(engine: AsyncEngine, caller: Caller) -> None:
    gateway = gateway_with(engine, FakeProvider(BUSY, BUSY, BUSY))
    with pytest.raises(ProviderError):
        await gateway.complete(caller, REQUEST)
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.error_kind, row.attempts) == ("failed", "rate_limited", 3)
    assert (row.input_tokens, row.output_tokens, row.cost_usd) == (None, None, None)


async def test_broken_stream_is_recorded_as_failed(engine: AsyncEngine, caller: Caller) -> None:
    gateway = gateway_with(engine, FakeProvider(BrokenStream(("Hel",), BUSY)))
    with pytest.raises(ProviderError):
        async for _ in gateway.stream(caller, REQUEST):
            pass
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.error_kind) == ("failed", "rate_limited")
    assert row.ttft_ms is not None


async def test_leaving_a_stream_early_is_recorded(engine: AsyncEngine, caller: Caller) -> None:
    provider = FakeProvider(ANSWER)
    gateway = gateway_with(engine, provider)
    async with aclosing(gateway.stream(caller, REQUEST)) as events:
        await anext(events)
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.cost_usd) == ("cancelled", None)
    # The whole estimate counts, or cancelling every answer would get around the limits.
    assert row.estimated_cost_usd == ESTIMATED_COST
    assert cast(OpenGuard, gateway.guard).used == [estimate_usage(REQUEST)]
    assert provider.closed_streams == 1


async def test_a_reader_that_stops_at_the_last_event_still_counts_as_success(
    engine: AsyncEngine, caller: Caller
) -> None:
    gateway = gateway_with(engine, FakeProvider(ANSWER))
    async with aclosing(gateway.stream(caller, REQUEST)) as events:
        async for event in events:
            if isinstance(event, StreamEnd):
                break
    assert (await only_row(engine, caller.org_id)).status == "succeeded"


async def test_a_cancelled_request_is_recorded(engine: AsyncEngine, caller: Caller) -> None:
    """Cancelled again and again, as the web framework does when the user disconnects."""
    provider = HangingProvider()
    gateway = gateway_with(engine, provider)
    request = asyncio.create_task(gateway.complete(caller, REQUEST))
    await provider.called.wait()
    while not request.done():
        request.cancel()
        await asyncio.sleep(0)
    await gateway.ledger.finish()

    assert request.cancelled()
    row = await only_row(engine, caller.org_id)
    assert (row.status, row.attempts) == ("cancelled", 1)
    assert row.estimated_cost_usd == ESTIMATED_COST


async def test_somebody_removed_during_the_call_is_still_recorded(
    engine: AsyncEngine, caller: Caller, tenants: Tenants
) -> None:
    await query(
        tenants.admin_url,
        "ALTER TABLE memberships DISABLE TRIGGER USER",
        f"DELETE FROM memberships WHERE user_id = '{caller.user_id}'",  # noqa: S608
    )
    await gateway_with(engine, FakeProvider(ANSWER)).complete(caller, REQUEST)
    assert (await only_row(engine, caller.org_id)).user_id == caller.user_id


async def test_the_answer_survives_a_broken_ledger(
    engine: AsyncEngine, caller: Caller, caplog: pytest.LogCaptureFixture
) -> None:
    nobody = Caller(org_id=uuid4(), user_id=None, feature="gateway_test")  # breaks a foreign key
    with caplog.at_level(logging.ERROR):
        response = await gateway_with(engine, FakeProvider(ANSWER)).complete(nobody, REQUEST)
    assert response == ANSWER
    [record] = caplog.records
    assert str(nobody.org_id) in record.getMessage()
    assert str(COST) in record.getMessage()
    assert MARKER not in record.getMessage()


async def test_nothing_is_sent_for_a_model_without_a_price(
    engine: AsyncEngine, caller: Caller
) -> None:
    provider = FakeProvider(ANSWER)
    with pytest.raises(UnknownModelError):
        await gateway_with(engine, provider).complete(
            caller, REQUEST.model_copy(update={"model": "not-in-the-list"})
        )
    assert provider.requests == []


async def test_a_provider_without_a_key_is_off(engine: AsyncEngine, caller: Caller) -> None:
    with pytest.raises(ProviderOffError):
        await gateway_with(engine, FakeProvider(ANSWER)).complete(
            caller, REQUEST.model_copy(update={"model": "gpt-6-luna"})
        )


async def test_shutdown_waits_for_calls_that_are_still_ending(
    engine: AsyncEngine, caller: Caller
) -> None:
    """A server that must stop cancels a request and does not wait for it."""
    provider = HangingProvider()
    gateway = gateway_with(engine, provider)
    request = asyncio.create_task(gateway.complete(caller, REQUEST))
    await provider.called.wait()
    request.cancel()
    await gateway.ledger.finish()  # the request has not even noticed yet
    assert (await only_row(engine, caller.org_id)).status == "cancelled"


class HangingEngine:
    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        await asyncio.Event().wait()
        yield


async def test_a_database_that_hangs_does_not_hold_back_the_answer(
    caller: Caller, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("app.gateway.ledger.WRITE_LIMIT", 0.01)
    gateway = gateway_with(cast(AsyncEngine, HangingEngine()), FakeProvider(ANSWER))
    async with asyncio.timeout(5):
        assert await gateway.complete(caller, REQUEST) == ANSWER
    assert "missing from the ledger" in caplog.text
