"""LLM limits per organization, with a fake provider behind the real app (needs `make up`)."""

import asyncio
from contextlib import aclosing
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.gateway.calls import Caller
from app.gateway.guard import TenantGuard, estimate_usage
from app.gateway.registry import get_model
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    ErrorKind,
    Message,
    ProviderError,
    Usage,
)
from app.limits.buckets import RateLimitedError
from tests.auth.conftest import LogInAs
from tests.gateway.fake_provider import BrokenStream, Outcome
from tests.gateway.test_try_prompt import use_fake
from tests.tenancy.helpers import Tenants, query, run_as_app

BODY = {"model": "claude-haiku-5-5", "prompt": "Hi", "max_tokens": 100}
ANSWER = CompletionResponse(
    text="Hello there",
    model="claude-exact",
    finish_reason="stop",
    usage=Usage(input_tokens=20, output_tokens=10),
)
MODEL = get_model("claude-haiku-5-5")
REQUEST = CompletionRequest(
    model="claude-haiku-5-5", messages=(Message(role="user", content="Hi"),), max_tokens=100
)


def bucket(org_id: UUID, kind: str) -> str:
    return f"limit:llm-{kind}:{org_id}"


@pytest.fixture(autouse=True)
async def own_organizations(tenants: Tenants, redis: Redis) -> None:
    """The sample organizations have the same ids in every test, and all tests share one Redis."""
    for org_id in (tenants.org_a, tenants.org_b):
        await redis.delete(bucket(org_id, "requests"), bucket(org_id, "tokens"))


async def set_limits(tenants: Tenants, org_id: UUID, requests: int, tokens: int) -> None:
    await query(
        tenants.admin_url,
        f"UPDATE organizations SET llm_requests_per_minute = {requests}, "  # noqa: S608
        f"llm_tokens_per_minute = {tokens} WHERE id = '{org_id}'",
    )


async def test_load(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    """Fifty requests at once: the limit passes, and the rest learn when to come back."""
    await set_limits(tenants, tenants.org_a, requests=10, tokens=1_000_000)
    provider = use_fake(app, *[ANSWER] * 50)
    await log_in_as("admin")
    responses = await asyncio.gather(*[client.post("/gateway/test", json=BODY) for _ in range(50)])
    refused = [response for response in responses if response.status_code == 429]
    passed = [response for response in responses if response.status_code == 200]
    assert len(passed) + len(refused) == 50
    assert 10 <= len(passed) <= 12  # one more comes back every 6 s
    assert len(provider.requests) == len(passed)
    assert all(1 <= int(response.headers["retry-after"]) <= 6 for response in refused)
    # Refused requests cost nothing, so they are not in the ledger.
    assert await query(tenants.admin_url, "SELECT count(*) FROM llm_calls") == [len(passed)]


async def test_one_organization_cannot_use_up_the_limit_of_another(
    tenants: Tenants, redis: Redis, settings: Settings
) -> None:
    for org_id in (tenants.org_a, tenants.org_b):
        await set_limits(tenants, org_id, requests=1, tokens=1_000)
    engine = create_async_engine(tenants.app_url)
    guard = TenantGuard(engine, redis, settings)
    await guard.admit(Caller(tenants.org_a, None, "gateway_test"), REQUEST, MODEL)
    with pytest.raises(RateLimitedError):
        await guard.admit(Caller(tenants.org_a, None, "gateway_test"), REQUEST, MODEL)
    await guard.admit(Caller(tenants.org_b, None, "gateway_test"), REQUEST, MODEL)
    await engine.dispose()


@pytest.mark.parametrize("stream", [False, True])
async def test_the_token_limit(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants, stream: bool
) -> None:
    await set_limits(tenants, tenants.org_a, requests=1_000, tokens=150)
    use_fake(app, *[ANSWER] * 5)
    await log_in_as("admin")
    body = BODY | {"stream": stream}
    # Each reserves 111 and gives back 81, so 120 and then 90 are left.
    assert (await client.post("/gateway/test", json=body)).status_code == 200
    assert (await client.post("/gateway/test", json=body)).status_code == 200
    refused = await client.post("/gateway/test", json=body)
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1


async def test_a_request_that_can_never_fit(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await set_limits(tenants, tenants.org_a, requests=10, tokens=50)
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    assert (await client.post("/gateway/test", json=BODY)).status_code == 413
    assert provider.requests == []


def failed(
    kind: ErrorKind, status: int | None = None, *, never_sent: bool = False
) -> ProviderError:
    return ProviderError("anthropic", kind, status, never_sent=never_sent)


@pytest.mark.parametrize(
    ("outcome", "used"),
    [
        (ANSWER, 30),
        (failed("invalid_request"), 0),  # refused by the provider, so free
        (failed("unknown"), 111),  # may have been charged, so the whole estimate counts
        (BrokenStream(("Hel",), failed("rate_limited")), 111),
        (BrokenStream(("Hel",), failed("unavailable", 529)), 111),
    ],
)
async def test_what_counts_against_the_limit(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
    redis: Redis,
    outcome: Outcome,
    used: int,
) -> None:
    await set_limits(tenants, tenants.org_a, requests=1_000, tokens=1_000)
    use_fake(app, outcome)
    await log_in_as("admin")
    await client.post("/gateway/test", json=BODY | {"stream": True})
    left = float(await redis.hget(bucket(tenants.org_a, "tokens"), "left") or "nan")
    assert 1_000 - used <= left <= min(1_000, 1_000 - used + 50)  # it refills meanwhile


async def test_cancelled_calls_use_up_the_limit(
    app: FastAPI, tenants: Tenants, redis: Redis
) -> None:
    await set_limits(tenants, tenants.org_a, requests=1_000, tokens=150)
    use_fake(app, ANSWER, ANSWER)
    caller = Caller(tenants.org_a, None, "gateway_test")
    async with aclosing(app.state.gateway.stream(caller, REQUEST)) as events:
        await anext(events)
    with pytest.raises(RateLimitedError):
        await app.state.gateway.complete(caller, REQUEST)


async def test_no_llm_calls_without_redis(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, settings: Settings
) -> None:
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    async with Redis.from_url("redis://localhost:1") as broken:
        app.state.gateway.guard = TenantGuard(app.state.engine, broken, settings)
        assert (await client.post("/gateway/test", json=BODY)).status_code == 503
    assert provider.requests == []


async def test_the_app_cannot_raise_a_limit(tenants: Tenants) -> None:
    statement = "UPDATE organizations SET llm_requests_per_minute = 1000000"
    with pytest.raises(DBAPIError, match="permission denied"):
        await asyncio.to_thread(run_as_app, tenants.app_url, tenants.org_a, statement)


def test_the_estimate_counts_every_text() -> None:
    request = REQUEST.model_copy(
        update={"system": "x" * 300, "messages": (Message(role="user", content="語" * 100),)}
    )
    assert estimate_usage(request) == Usage(input_tokens=200 + 1 + 20, output_tokens=100)
