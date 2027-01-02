"""The monthly budget and the usage page's data (needs `make up`)."""

import logging
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis

from app.gateway.budget import Budget, month_start, next_month_start
from app.gateway.calls import Caller
from app.gateway.registry import load_models
from app.gateway.types import ProviderError
from tests.auth.conftest import LogInAs
from tests.gateway.fake_provider import Outcome
from tests.gateway.test_guard import ANSWER, BODY, REQUEST, bucket, failed
from tests.gateway.test_try_prompt import use_fake
from tests.tenancy.helpers import Tenants, query


@pytest.fixture(autouse=True)
async def clean_redis(tenants: Tenants, redis: Redis) -> None:
    keys = [key async for key in redis.scan_iter("budget-warning:*")]
    await redis.delete(bucket(tenants.org_a, "requests"), bucket(tenants.org_a, "tokens"), *keys)


async def spend(tenants: Tenants, org_id: UUID, usd: str, when: str = "now()") -> None:
    await query(
        tenants.admin_url,
        "INSERT INTO llm_calls (org_id, feature, provider, model, status, attempts, latency_ms, "  # noqa: S608
        "input_tokens, cached_input_tokens, cache_write_input_tokens, output_tokens, cost_usd, "
        f"created_at) VALUES ('{org_id}', 'gateway_test', 'openai', 'gpt-6-luna', 'succeeded', 1, "
        f"5, 100, 0, 0, 50, {usd}, {when})",
    )


async def set_budget(tenants: Tenants, org_id: UUID, usd: str) -> None:
    await query(
        tenants.admin_url,
        f"UPDATE organizations SET monthly_budget_usd = {usd} WHERE id = '{org_id}'",  # noqa: S608
    )


@pytest.mark.parametrize(
    ("limit", "used", "status"),
    [
        ("10", "7.99", "ok"),
        ("10", "8", "warning"),
        ("10", "9.99", "warning"),
        ("10", "10", "blocked"),
        ("0", "0", "blocked"),
    ],
)
def test_status(limit: str, used: str, status: str) -> None:
    assert Budget(Decimal(limit), Decimal(used)).status == status


def test_months() -> None:
    december = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    assert month_start(december) == datetime(2026, 12, 1, tzinfo=UTC)
    assert next_month_start(december) == datetime(2027, 1, 1, tzinfo=UTC)
    assert next_month_start(datetime(2027, 1, 31, tzinfo=UTC)) == datetime(2027, 2, 1, tzinfo=UTC)


@pytest.mark.parametrize("stream", [False, True])
async def test_blocked_at_the_budget(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants, stream: bool
) -> None:
    await set_budget(tenants, tenants.org_a, "2")
    await spend(tenants, tenants.org_a, "2")
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"stream": stream})
    assert response.status_code == 402
    assert "used up its AI budget" in response.json()["detail"]
    assert provider.requests == []


async def test_only_this_month_and_this_organization_count(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await set_budget(tenants, tenants.org_a, "2")
    await spend(tenants, tenants.org_b, "50")
    await spend(tenants, tenants.org_a, "50", "date_trunc('month', now(), 'UTC') - interval '1 s'")
    use_fake(app, ANSWER)
    await log_in_as("admin")
    assert (await client.post("/gateway/test", json=BODY)).status_code == 200
    usage = (await client.get("/usage")).json()
    assert (usage["calls"], usage["status"]) == (1, "ok")


async def test_a_free_model_still_works(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await set_budget(tenants, tenants.org_a, "0")
    provider = use_fake(app, ANSWER)
    app.state.gateway.providers = {"ollama": provider}
    await log_in_as("admin")
    [free] = [name for name, model in load_models().items() if model.provider == "ollama"]
    assert (await client.post("/gateway/test", json=BODY | {"model": free})).status_code == 200


async def test_the_warning_is_logged_once(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await set_budget(tenants, tenants.org_a, "10")
    await spend(tenants, tenants.org_a, "8")
    use_fake(app, ANSWER, ANSWER)
    await log_in_as("admin")
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            assert (await client.post("/gateway/test", json=BODY)).status_code == 200
    assert caplog.text.count("of its monthly budget") == 1
    assert (await client.get("/usage")).json()["status"] == "warning"


async def test_each_organization_gets_its_own_warning(
    app: FastAPI, tenants: Tenants, caplog: pytest.LogCaptureFixture
) -> None:
    use_fake(app, ANSWER, ANSWER)
    with caplog.at_level(logging.WARNING):
        for org_id in (tenants.org_a, tenants.org_b):
            await set_budget(tenants, org_id, "10")
            await spend(tenants, org_id, "8")
            await app.state.gateway.complete(Caller(org_id, None, "gateway_test"), REQUEST)
    for org_id in (tenants.org_a, tenants.org_b):
        assert caplog.text.count(f"Organization {org_id} has used") == 1


@pytest.mark.parametrize(
    ("outcome", "estimate"),
    [
        # 11 input tokens x 0.10 + 100 output tokens x 0.50, per million
        (ProviderError("anthropic", "unknown"), Decimal("0.0000511")),
        (ProviderError("anthropic", "invalid_request"), Decimal(0)),
        (ANSWER, None),
    ],
)
async def test_a_call_with_unknown_cost_counts_with_an_estimate(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
    outcome: Outcome,
    estimate: Decimal | None,
) -> None:
    use_fake(app, outcome)
    await log_in_as("admin")
    await client.post("/gateway/test", json=BODY)
    assert await query(tenants.admin_url, "SELECT estimated_cost_usd FROM llm_calls") == [estimate]
    usage = (await client.get("/usage")).json()
    assert Decimal(usage["estimated_usd"]) == (estimate or 0)
    if estimate is not None:
        assert Decimal(usage["spent_usd"]) == estimate


TIMEOUT = failed("timeout")
OVERLOADED = failed("unavailable", 529)
NO_CONNECTION = failed("unavailable", never_sent=True)
LOST_CONNECTION = failed("unavailable")


@pytest.mark.parametrize(
    ("outcomes", "is_free"),
    [
        ([OVERLOADED] * 3, True),
        ([NO_CONNECTION] * 3, True),
        ([failed("timeout", never_sent=True)] * 3, True),
        ([LOST_CONNECTION] * 3, False),  # it may have written an answer that never reached us
        ([failed("timeout", 504)] * 3, False),
        ([failed("unavailable", 502)] * 3, False),  # a proxy may have lost the answer
        ([TIMEOUT, OVERLOADED, NO_CONNECTION], False),  # the first one may be on the bill
    ],
)
async def test_an_outage_does_not_use_up_the_budget(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    outcomes: list[Outcome],
    is_free: bool,
) -> None:
    provider = use_fake(app, *outcomes)
    await log_in_as("admin")
    await client.post("/gateway/test", json=BODY)
    assert len(provider.requests) == 3
    spent = Decimal((await client.get("/usage")).json()["spent_usd"])
    assert (spent == 0) is is_free


async def test_usage(client: AsyncClient, log_in_as: LogInAs, tenants: Tenants) -> None:
    await set_budget(tenants, tenants.org_a, "4")
    await spend(tenants, tenants.org_a, "1.5")
    await spend(tenants, tenants.org_a, "0.0000001")
    await spend(tenants, tenants.org_b, "3")
    await log_in_as("admin")
    usage = (await client.get("/usage")).json()
    assert (usage["budget_usd"], usage["spent_usd"]) == ("4", "1.5000001")
    line = {"calls": 2, "tokens": 300, "cost_usd": "1.5000001"}
    assert usage["by_model"] == [{"name": "gpt-6-luna"} | line]
    assert usage["by_feature"] == [{"name": "gateway_test"} | line]
    [day] = usage["by_day"]
    assert (day["calls"], day["cost_usd"]) == (2, "1.5000001")


async def test_usage_of_a_new_organization(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")
    usage = (await client.get("/usage")).json()
    assert (usage["spent_usd"], usage["budget_usd"], usage["by_day"]) == ("0", "10", [])


async def test_signing_up_again_gives_no_money_to_spend(
    app: FastAPI, client: AsyncClient, tenants: Tenants
) -> None:
    """Otherwise every new organization would be another budget."""
    password = "a long test phrase"  # noqa: S105  # pragma: allowlist secret
    person = {"email": "new@example.com", "password": password}
    names = {"organization_name": "New", "name": "New"}
    assert (await client.post("/auth/signup", json=person | names)).status_code == 201
    login = (await client.post("/auth/login", json=person)).json()
    client.headers["Authorization"] = f"Bearer {login['access_token']}"

    provider = use_fake(app, ANSWER)
    response = await client.post("/gateway/test", json=BODY)
    assert response.status_code == 402
    assert "not switched on" in response.json()["detail"]
    assert provider.requests == []

    app.state.gateway.providers = {"ollama": provider}
    [free] = [name for name, model in load_models().items() if model.provider == "ollama"]
    assert (await client.post("/gateway/test", json=BODY | {"model": free})).status_code == 200
