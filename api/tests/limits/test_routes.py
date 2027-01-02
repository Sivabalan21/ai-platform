"""Limits for routes before login, and for uploads (needs `make up`)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from ipaddress import IPv6Address
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from app.auth.tokens import create_access_token
from app.limits.dependencies import limit_caller, network_of
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import Tenants, query

WRONG = {"email": "nobody@x.test", "password": "wrong-password"}  # pragma: allowlist secret


@asynccontextmanager
async def client_at(app: FastAPI, address: str) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app, raise_app_exceptions=False, client=(address, 1))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def new_address() -> str:
    """Tests share one Redis, so each needs an address that nobody else uses."""
    return str(IPv6Address(uuid4().int))


async def test_too_many_logins_from_one_address(app: FastAPI) -> None:
    app.state.settings = app.state.settings.model_copy(update={"public_requests_per_minute": 3})
    async with client_at(app, new_address()) as client:
        codes = [(await client.post("/auth/login", json=WRONG)).status_code for _ in range(3)]
        assert codes == [401, 401, 401]
        refused = await client.post("/auth/login", json=WRONG)
        assert refused.status_code == 429
        assert 1 <= int(refused.headers["retry-after"]) <= 20
        # Another route does not give new attempts.
        assert (await client.post("/auth/signup", json={})).status_code == 429
    async with client_at(app, new_address()) as other:
        assert (await other.post("/auth/login", json=WRONG)).status_code == 401


async def test_login_still_works_without_redis(
    app: FastAPI, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    async with Redis.from_url("redis://localhost:1") as broken:
        app.state.redis = broken
        assert (await client.post("/auth/login", json=WRONG)).status_code == 401
    assert "Rate limits are not available" in caplog.text


async def test_too_many_uploads(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await log_in_as("admin")
    await app.state.redis.delete(
        *[key async for key in app.state.redis.scan_iter("limit:uploads:*")] or ["none"]
    )
    app.state.settings = app.state.settings.model_copy(update={"uploads_per_minute": 1})
    path = f"/projects/{uuid4()}/documents?name=a.txt"
    assert (await client.post(path, content=b"x")).status_code == 404
    refused = await client.post(path, content=b"x")
    assert refused.status_code == 429
    assert "retry-after" in refused.headers

    await log_in_as("engineer")  # a colleague
    assert (await client.post(path, content=b"x")).status_code == 404
    [hana] = await query(tenants.admin_url, "SELECT id FROM users WHERE email = 'hana@acme-b.test'")
    token = create_access_token(
        app.state.settings.secret_key, user_id=UUID(str(hana)), org_id=tenants.org_b
    )
    other = {"Authorization": f"Bearer {token}"}
    assert (await client.post(path, content=b"x", headers=other)).status_code == 404


def test_every_route_that_checks_a_password_or_invite_is_limited(app: FastAPI) -> None:
    limited = {
        route.path
        for route in iter_route_contexts(app.routes)
        if (dependant := getattr(route, "dependant", None))  # the API docs have none
        and any(item.call is limit_caller for item in dependant.dependencies)
    }
    assert limited == {
        "/auth/signup",
        "/auth/confirm-signup",
        "/auth/confirm-join",
        "/auth/login",
        "/auth/accept-invite",
        "/auth/join-requests",
        "/auth/google/login",
        "/auth/google/callback",
        "/auth/google/choose-organization",
        "/auth/google/link",
        "/auth/google/accept-invite",
    }


@pytest.mark.parametrize(
    ("host", "network"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:0db8:0001:0002"),
        ("2001:db8:1:2:bbbb::9", "2001:0db8:0001:0002"),
        ("", "unknown"),
    ],
)
def test_network_of(host: str, network: str) -> None:
    assert network_of(host) == network
