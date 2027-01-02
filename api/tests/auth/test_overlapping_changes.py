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

from app.auth import join_requests
from app.auth.context import AuthContext
from app.auth.invites import create_invite, refuse_member
from app.auth.join_requests import MAX_OPEN_REQUESTS
from app.auth.tokens import hash_token
from app.tenancy.current_org import set_current_org
from app.tenancy.seed import PASSWORD
from tests.auth.conftest import LogInAs
from tests.auth.join_helpers import NEW, NEW_PASSWORD, ask, ask_and_confirm, confirm_join
from tests.tenancy.helpers import Tenants, query, wait_until_blocked

type During = Callable[[str, Awaitable[Response]], Awaitable[Response]]

REMOVE = "DELETE FROM memberships WHERE user_id = (SELECT id FROM users WHERE name = '{}')"
GIVE = (
    "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = '{}') "
    "WHERE user_id = (SELECT id FROM users WHERE name = '{}')"
)
DELETE_SUPPORT = "DELETE FROM roles WHERE name = 'Support'"
APPROVE = (
    "SELECT approve_join_request(j.id, r.id, m.user_id) FROM join_requests j, roles r, "
    "memberships m WHERE r.name = 'viewer' LIMIT 1"
)
REJECT = "SELECT reject_join_request(j.id, m.user_id) FROM join_requests j, memberships m LIMIT 1"
ROLES_OF_NINA = (
    "SELECT r.name FROM memberships m JOIN roles r ON r.id = m.role_id "
    "JOIN users u ON u.id = m.user_id WHERE u.name = 'Nina'"
)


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


@pytest.fixture
async def request_url(client: AsyncClient, ids: dict[str, str], link: str) -> str:
    """An open request from Nina. The client is logged in as Asha."""
    await ask_and_confirm(client, link)
    [waiting] = (await client.get("/join-requests")).json()
    return f"/join-requests/{waiting['id']}"


@pytest.mark.parametrize(
    ("first", "second", "roles"),
    [
        (APPROVE, "approve", ["viewer"]),
        (APPROVE, "reject", ["viewer"]),
        (REJECT, "approve", []),
        (REJECT, "reject", []),
    ],
)
async def test_only_the_first_answer_to_a_request_counts(
    tenants: Tenants,
    client: AsyncClient,
    request_url: str,
    during: During,
    first: str,
    second: str,
    roles: list[str],
) -> None:
    body = {"role": "admin"} if second == "approve" else None

    response = await during(first, client.post(f"{request_url}/{second}", json=body))

    assert response.status_code == 404
    assert await query(tenants.admin_url, ROLES_OF_NINA) == roles


async def test_confirming_the_email_while_the_request_is_rejected(
    tenants: Tenants, client: AsyncClient, link: str, during: During
) -> None:
    await ask(client, link)

    assert (await during(REJECT, confirm_join(client))).status_code == 400

    confirmed = "SELECT email_verified_at IS NOT NULL FROM join_requests"
    assert await query(tenants.admin_url, confirmed) == [False]


async def test_approving_with_a_role_that_is_being_deleted(
    tenants: Tenants, client: AsyncClient, request_url: str, during: During
) -> None:
    request = client.post(f"{request_url}/approve", json={"role": "Support"})

    assert (await during(DELETE_SUPPORT, request)).status_code == 422
    assert await query(tenants.admin_url, "SELECT name FROM users WHERE name = 'Nina'") == []


@pytest.fixture
async def invite_for_nina(tenants: Tenants, app: FastAPI, ids: dict[str, str]) -> str:
    asha = AuthContext(user_id=UUID(ids["Asha"]), org_id=tenants.org_a)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await set_current_org(session, tenants.org_a)
        return (await create_invite(session, asha, email=NEW, role_name="pm")).token


async def test_approving_while_the_person_accepts_an_invite(
    tenants: Tenants, client: AsyncClient, request_url: str, invite_for_nina: str, during: During
) -> None:
    accept = f"SELECT accept_invite('{hash_token(invite_for_nina)}', NULL, 'Nina', 'hash')"  # noqa: S608

    response = await during(accept, client.post(f"{request_url}/approve", json={"role": "viewer"}))

    assert response.status_code == 409
    assert await query(tenants.admin_url, ROLES_OF_NINA) == ["pm"]


async def test_accepting_an_invite_while_the_request_is_approved(
    tenants: Tenants, client: AsyncClient, request_url: str, invite_for_nina: str, during: During
) -> None:
    body = {"token": invite_for_nina, "name": "Nina", "password": NEW_PASSWORD}

    response = await during(APPROVE, client.post("/auth/accept-invite", json=body))

    assert response.status_code == 400
    assert await query(tenants.admin_url, ROLES_OF_NINA) == ["viewer"]


async def test_no_invite_stays_open_when_it_is_sent_during_an_approval(
    tenants: Tenants, app: FastAPI, client: AsyncClient, ids: dict[str, str], request_url: str
) -> None:
    asha = AuthContext(user_id=UUID(ids["Asha"]), org_id=tenants.org_a)
    async with AsyncSession(app.state.engine) as session, session.begin():
        await set_current_org(session, tenants.org_a)
        await create_invite(session, asha, email=NEW, role_name="pm")
        request = client.post(f"{request_url}/approve", json={"role": "viewer"})
        approval = asyncio.create_task(request)
        await wait_until_blocked(tenants.admin_url)

    assert (await approval).status_code == 200
    assert await query(tenants.admin_url, "SELECT count(*) FROM invites") == [0]


@pytest.mark.parametrize(
    ("already_open", "email", "status"),
    [(0, NEW, 409), (MAX_OPEN_REQUESTS - 1, "last@example.com", 429)],
)
async def test_two_people_asking_at_once_take_turns(
    tenants: Tenants,
    client: AsyncClient,
    link: str,
    during: During,
    already_open: int,
    email: str,
    status: int,
) -> None:
    """The first takes the same lock as ask_to_join. The second must wait and then see it."""
    columns = "INSERT INTO join_requests (org_id, email, name, password_hash, expires_at) "
    values = f"SELECT '{tenants.org_a}', {{}}, 'N', 'x', now() + interval '1 day' FROM {{}}"  # noqa: S608
    fill = columns + values.format("n || '@example.com'", f"generate_series(1, {already_open}) n")
    await query(tenants.admin_url, fill)
    lock = f"SELECT pg_advisory_xact_lock(hashtextextended('join requests {tenants.org_a}', 0))"
    first = f"WITH l AS MATERIALIZED ({lock}) " + columns + values.format(f"'{email}'", "l")

    response = await during(first, ask(client, link))

    assert response.status_code == status


async def test_asking_again_while_the_request_is_approved(
    tenants: Tenants,
    app: FastAPI,
    client: AsyncClient,
    link: str,
    request_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The approval lands right after the membership check, wherever that check is."""

    async def refuse_then_approve(session: AsyncSession, email: str) -> None:
        await refuse_member(session, email)
        async with app.state.engine.begin() as connection:
            await set_current_org(connection, tenants.org_a)
            await connection.execute(text(APPROVE))

    monkeypatch.setattr(join_requests, "refuse_member", refuse_then_approve)

    assert (await ask(client, link)).status_code == 409
