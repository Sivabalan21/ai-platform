"""Refresh and logout through the real API and database (needs `make up`)."""

import asyncio
import logging

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from app.auth.refresh import rotate
from app.auth.tokens import hash_token
from app.core.config import Settings
from app.tenancy.seed import PASSWORD
from tests.tenancy.helpers import ALLOW_NO_ADMIN, Tenants, query, wait_until_blocked


async def log_in(client: AsyncClient) -> str:
    """Log in as Asha and return the refresh token."""
    login = {"email": "asha@acme-a.test", "password": PASSWORD}
    response = await client.post("/auth/login", json=login)
    return str(response.json()["refresh_token"])


async def refresh(client: AsyncClient, token: str) -> Response:
    return await client.post("/auth/refresh", json={"refresh_token": token})


async def log_out(client: AsyncClient, token: str) -> Response:
    return await client.post("/auth/logout", json={"refresh_token": token})


async def test_refresh_returns_a_new_pair_for_the_same_user_and_org(
    tenants: Tenants, client: AsyncClient, settings: Settings
) -> None:
    first = await log_in(client)

    response = await refresh(client, first)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    claims = jwt.decode(
        body["access_token"], settings.secret_key.get_secret_value(), algorithms=["HS256"]
    )
    [asha] = await query(tenants.admin_url, "SELECT id FROM users WHERE email = 'asha@acme-a.test'")
    assert (claims["sub"], claims["org_id"]) == (str(asha), str(tenants.org_a))
    assert body["refresh_token"] != first
    assert (await refresh(client, body["refresh_token"])).status_code == 200


async def test_reuse_ends_the_login_for_everyone_holding_a_token(
    tenants: Tenants, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    stolen = await log_in(client)
    newest = (await refresh(client, stolen)).json()["refresh_token"]
    other_login = await log_in(client)

    with caplog.at_level(logging.WARNING):
        reused = await refresh(client, stolen)

    assert reused.status_code == 401
    assert (await refresh(client, newest)).status_code == 401
    assert (await refresh(client, other_login)).status_code == 200  # a separate family
    assert "refresh token reused" in caplog.text
    assert stolen not in caplog.text


async def test_simultaneous_use_of_one_token_succeeds_once_and_ends_the_login(
    tenants: Tenants, client: AsyncClient
) -> None:
    token = await log_in(client)

    responses = await asyncio.gather(*(refresh(client, token) for _ in range(4)))

    assert sorted(response.status_code for response in responses) == [200, 401, 401, 401]
    [winner] = [response for response in responses if response.status_code == 200]
    assert (await refresh(client, winner.json()["refresh_token"])).status_code == 401


async def test_second_request_waits_for_the_first_and_then_sees_the_token_as_used(
    tenants: Tenants, app: FastAPI, client: AsyncClient, settings: Settings
) -> None:
    """Fails every time if the row lock is removed, unlike the test above."""
    token = await log_in(client)

    async with app.state.engine.begin() as connection:
        first = await rotate(connection, settings.secret_key, hash_token(token))
        second = asyncio.create_task(refresh(client, token))
        await wait_until_blocked(tenants.admin_url)

    assert first is not None
    assert (await second).status_code == 401
    assert (await refresh(client, first.refresh_token)).status_code == 401


async def test_refreshing_does_not_extend_the_login(tenants: Tenants, client: AsyncClient) -> None:
    token = await log_in(client)
    read_expiry = "SELECT expires_at FROM refresh_token_families"
    before = await query(tenants.admin_url, read_expiry)

    newest = (await refresh(client, token)).json()["refresh_token"]
    assert await query(tenants.admin_url, read_expiry) == before

    await query(tenants.admin_url, "UPDATE refresh_token_families SET expires_at = now()")
    assert (await refresh(client, newest)).status_code == 401


async def test_logout_ends_only_this_login(tenants: Tenants, client: AsyncClient) -> None:
    token = await log_in(client)
    other_login = await log_in(client)

    assert (await log_out(client, token)).status_code == 204

    assert (await refresh(client, token)).status_code == 401
    assert (await refresh(client, other_login)).status_code == 200


async def test_logout_revokes_one_family_in_the_database(
    tenants: Tenants, client: AsyncClient
) -> None:
    token = await log_in(client)
    await log_in(client)

    await log_out(client, token)

    revoked = "SELECT count(*) FROM refresh_token_families WHERE revoked_at IS NOT NULL"
    assert await query(tenants.admin_url, revoked) == [1]


async def test_unknown_tokens_are_refused_without_an_error(
    tenants: Tenants, client: AsyncClient
) -> None:
    assert (await refresh(client, "unknown")).status_code == 401
    assert (await log_out(client, "unknown")).status_code == 204


async def test_removed_member_cannot_refresh(tenants: Tenants, client: AsyncClient) -> None:
    token = await log_in(client)
    await query(tenants.admin_url, ALLOW_NO_ADMIN, "DELETE FROM memberships")

    assert (await refresh(client, token)).status_code == 401
