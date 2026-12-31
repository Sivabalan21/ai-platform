"""Two people changing the same thing at the same moment (needs `make up`).

Each test holds the first change open until the second request is waiting for it. That way they
overlap every time, and a missing lock cannot go unnoticed.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.auth.invites import create_invite
from app.tenancy.current_org import set_current_org
from app.tenancy.seed import PASSWORD
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import Tenants, query, wait_until_blocked

type During = Callable[[str, Awaitable[Response]], Awaitable[Response]]

REMOVE = "DELETE FROM memberships WHERE user_id = (SELECT id FROM users WHERE name = '{}')"
GIVE = (
    "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = '{}') "
    "WHERE user_id = (SELECT id FROM users WHERE name = '{}')"
)
DELETE_SUPPORT = "DELETE FROM roles WHERE name = 'Support'"


@pytest.fixture
def during(app: FastAPI, tenants: Tenants) -> During:
    """Run a change in acme-a, send the request while it is not committed, then commit it."""

    async def run(change: str, request: Awaitable[Response]) -> Response:
        async with app.state.engine.begin() as connection:
            await set_current_org(connection, tenants.org_a)
            await connection.execute(text(change))
            waiting = asyncio.ensure_future(request)
            await wait_until_blocked(tenants.admin_url)
        return await waiting

    return run


@pytest.fixture
async def ids(client: AsyncClient, log_in_as: LogInAs) -> dict[str, str]:
    """User ids by name. The client is logged in as Asha, and a custom role "Support" exists."""
    await log_in_as("admin")
    await client.post("/roles", json={"name": "Support", "permissions": []})
    return {member["name"]: member["user_id"] for member in (await client.get("/members")).json()}


@pytest.fixture
async def as_hr(client: AsyncClient, log_in_as: LogInAs, ids: dict[str, str]) -> None:
    """Log in as Emil, who may manage and invite members but is weaker than an admin."""
    permissions = ["members:read", "members:manage", "members:invite"]
    permissions += ["projects:read", "documents:read"]
    await client.post("/roles", json={"name": "HR", "permissions": permissions})
    admin = client.headers["Authorization"]
    await log_in_as("analyst")
    emil = client.headers["Authorization"]
    client.headers["Authorization"] = admin
    await client.patch(f"/members/{ids['Emil']}", json={"role": "HR"})
    client.headers["Authorization"] = emil


async def test_giving_a_role_that_is_being_deleted(
    client: AsyncClient, ids: dict[str, str], during: During
) -> None:
    request = client.patch(f"/members/{ids['Ben']}", json={"role": "Support"})

    assert (await during(DELETE_SUPPORT, request)).status_code == 422


async def test_inviting_with_a_role_that_is_being_deleted(
    client: AsyncClient, ids: dict[str, str], during: During
) -> None:
    request = client.post("/invites", json={"email": "nina@example.com", "role": "Support"})

    assert (await during(DELETE_SUPPORT, request)).status_code == 422


async def test_deleting_a_role_that_is_being_given(
    client: AsyncClient, ids: dict[str, str], during: During
) -> None:
    roles = (await client.get("/roles")).json()
    [support] = [role["id"] for role in roles if role["name"] == "Support"]

    response = await during(GIVE.format("Support", "Ben"), client.delete(f"/roles/{support}"))

    assert response.status_code == 409


@pytest.mark.usefixtures("as_hr")
async def test_inviting_while_being_removed(client: AsyncClient, during: During) -> None:
    request = client.post("/invites", json={"email": "nina@example.com", "role": "viewer"})

    assert (await during(REMOVE.format("Emil"), request)).status_code == 401


async def test_logging_in_while_being_removed(client: AsyncClient, during: During) -> None:
    login = {"email": "ben@acme-a.test", "password": PASSWORD}

    response = await during(REMOVE.format("Ben"), client.post("/auth/login", json=login))

    assert response.status_code == 403


@pytest.mark.usefixtures("as_hr")
@pytest.mark.parametrize("action", ["demote", "remove"])
async def test_acting_on_a_member_who_is_being_promoted(
    client: AsyncClient, ids: dict[str, str], during: During, action: str
) -> None:
    url = f"/members/{ids['Fatima']}"
    request = (
        client.delete(url) if action == "remove" else client.patch(url, json={"role": "viewer"})
    )

    response = await during(GIVE.format("admin", "Fatima"), request)

    assert response.status_code == 403


@pytest.mark.usefixtures("as_hr")
async def test_weaker_invite_cannot_replace_a_stronger_one_sent_at_the_same_moment(
    tenants: Tenants, app: FastAPI, client: AsyncClient, ids: dict[str, str]
) -> None:
    boss = "boss@example.com"
    asha = AuthContext(user_id=UUID(ids["Asha"]), org_id=tenants.org_a)

    async with AsyncSession(app.state.engine) as session, session.begin():
        await set_current_org(session, tenants.org_a)
        await create_invite(session, asha, email=boss, role_name="admin")
        request = client.post("/invites", json={"email": boss, "role": "viewer"})
        weaker = asyncio.create_task(request)
        await wait_until_blocked(tenants.admin_url)

    assert (await weaker).status_code == 403
    role = "SELECT r.name FROM invites i JOIN roles r ON r.id = i.role_id"
    assert await query(tenants.admin_url, role) == ["admin"]


async def test_removing_a_member_during_their_token_refresh_does_not_deadlock(
    tenants: Tenants, app: FastAPI, client: AsyncClient
) -> None:
    login = {"email": "ben@acme-a.test", "password": PASSWORD}
    token = (await client.post("/auth/login", json=login)).json()["refresh_token"]

    async with app.state.engine.begin() as connection:
        await set_current_org(connection, tenants.org_a)
        await connection.execute(text("SELECT id FROM refresh_token_families FOR UPDATE"))
        request = client.post("/auth/refresh", json={"refresh_token": token})
        refresh = asyncio.create_task(request)
        await wait_until_blocked(tenants.admin_url)
        # If the waiting refresh already held the token, this would block forever.
        await connection.execute(text(REMOVE.format("Ben")))

    assert (await refresh).status_code == 401
