"""How many emails strangers can make us send (needs `make up`)."""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from redis.asyncio import Redis

from app.auth.tokens import create_access_token
from tests.auth.conftest import LogInAs
from tests.auth.fake_mailer import mailer_of
from tests.auth.join_helpers import NEW_PASSWORD, ask
from tests.tenancy.helpers import Tenants, query


@pytest.fixture
async def strict(app: FastAPI) -> None:
    """Two emails per address and three per organization. Tests share Redis, so start at zero."""
    limits = {"emails_per_address_per_hour": 2, "emails_per_organization_per_hour": 3}
    app.state.settings = app.state.settings.model_copy(update=limits)
    redis = app.state.redis
    await redis.delete(*[key async for key in redis.scan_iter("limit:emails:*")] or ["none"])


def new_address() -> str:
    return f"{uuid4().hex}@example.com"


async def invite(client: AsyncClient, email: str) -> int:
    body = {"email": email, "role": "viewer"}
    return (await client.post("/invites", json=body)).status_code


@pytest.mark.usefixtures("strict")
async def test_one_address_has_one_limit_for_all_kinds_of_emails(
    client: AsyncClient, link: str
) -> None:
    address = new_address()
    names = {"organization_name": "Own", "name": "Nina"}
    signup = names | {"email": address, "password": NEW_PASSWORD}

    assert (await client.post("/auth/signup", json=signup)).status_code == 202
    assert await invite(client, address) == 201
    assert await invite(client, address) == 429
    assert (await ask(client, link, address)).status_code == 429
    refused = await client.post("/auth/signup", json=signup)
    assert refused.status_code == 429
    assert 3500 < int(refused.headers["retry-after"]) <= 3600
    assert len(mailer_of(client).sent) == 2


@pytest.mark.usefixtures("strict")
async def test_rejecting_a_request_does_not_allow_more_emails(
    client: AsyncClient, link: str
) -> None:
    """An admin could otherwise ask and reject in turn, with the address of a stranger."""
    address = new_address()
    codes = []
    for _ in range(3):
        codes.append((await ask(client, link, address)).status_code)
        for waiting in (await client.get("/join-requests")).json():
            await client.post(f"/join-requests/{waiting['id']}/reject")

    assert codes == [202, 202, 429]
    # The refused request is gone, so it does not block the address later.
    assert (await client.get("/join-requests")).json() == []


@pytest.mark.usefixtures("strict")
async def test_each_organization_has_its_own_limit(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await log_in_as("admin")
    assert [await invite(client, new_address()) for _ in range(4)] == [201, 201, 201, 429]

    [hana] = await query(tenants.admin_url, "SELECT id FROM users WHERE email = 'hana@acme-b.test'")
    token = create_access_token(app.state.settings.secret_key, user_id=hana, org_id=tenants.org_b)  # type: ignore[arg-type]
    client.headers["Authorization"] = f"Bearer {token}"
    assert await invite(client, new_address()) == 201


async def test_nothing_is_sent_without_redis(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    async with Redis.from_url("redis://localhost:1") as broken:
        app.state.redis = broken
        assert await invite(client, new_address()) == 503
    assert mailer_of(client).sent == []


async def test_redis_holds_no_addresses(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    address = new_address()
    await invite(client, address)

    keys = [key async for key in app.state.redis.scan_iter("limit:emails:*")]
    assert keys
    assert not any(address.encode() in key for key in keys)
