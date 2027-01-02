"""Inviting people and accepting an invite (needs `make up`)."""

import asyncio

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.invites import ACCEPT_INVITE
from app.auth.tokens import hash_token
from tests.auth.conftest import LogInAs
from tests.auth.fake_mailer import mailer_of
from tests.auth.join_helpers import NEW, NEW_PASSWORD, ask, sign_up
from tests.tenancy.helpers import (
    ALLOW_NO_ADMIN,
    ORG_A,
    ORG_B,
    Tenants,
    query,
    run_as_app,
    run_sql,
    wait_until_blocked,
)

MEMBERS = (
    "SELECT u.email || ' ' || r.name FROM memberships m JOIN users u ON u.id = m.user_id "
    "JOIN roles r ON r.id = m.role_id WHERE m.org_id = '{}'"
)


async def invite(client: AsyncClient, email: str = NEW, role: str = "engineer") -> Response:
    return await client.post("/invites", json={"email": email, "role": role})


async def invite_token(client: AsyncClient, email: str = NEW, role: str = "engineer") -> str:
    """Invite somebody and read the secret from their email."""
    response = await invite(client, email, role)
    assert response.status_code == 201, response.text
    token = mailer_of(client).newest_token(response.json()["email"], "/invite")
    assert token not in response.text  # the admin must not get it
    return token


async def accept(client: AsyncClient, token: str, **body: str) -> Response:
    return await client.post("/auth/accept-invite", json={"token": token, **body})


async def test_new_person_joins_with_the_invited_role(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    token = await invite_token(client, "Nina@Example.com", "analyst")

    response = await accept(client, token, name="Nina", password=NEW_PASSWORD)

    assert response.status_code == 200
    assert response.json() == {"organization_id": str(tenants.org_a)}
    assert f"{NEW} analyst" in await query(tenants.admin_url, MEMBERS.format(tenants.org_a))
    login = await client.post("/auth/login", json={"email": NEW, "password": NEW_PASSWORD})
    assert login.json()["organization_id"] == str(tenants.org_a)


async def test_only_the_hash_of_the_secret_is_stored(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    token = await invite_token(client)

    [row] = await query(tenants.admin_url, "SELECT i::text FROM invites i")
    assert NEW in row
    assert token not in row


async def test_invite_works_once_even_when_used_simultaneously(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    token = await invite_token(client)

    responses = await asyncio.gather(
        *(accept(client, token, name="Nina", password=NEW_PASSWORD) for _ in range(3))
    )

    assert sorted(response.status_code for response in responses) == [200, 400, 400]
    assert (await accept(client, token, name="N", password=NEW_PASSWORD)).status_code == 400


async def test_accepting_deletes_the_open_request_of_the_same_person(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    await ask(client, link, "other@example.com")
    token = await invite_token(client)

    assert (await accept(client, token, name="Nina", password=NEW_PASSWORD)).status_code == 200

    requests = "SELECT email FROM join_requests"
    assert await query(tenants.admin_url, requests) == ["other@example.com"]


@pytest.fixture
async def outsider(tenants: Tenants, client: AsyncClient) -> str:
    """Somebody who already has an account, in a company of their own."""
    email = "omar@example.com"
    await sign_up(client, email)
    return email


async def test_invite_cannot_take_over_an_existing_account(
    tenants: Tenants,
    client: AsyncClient,
    log_in_as: LogInAs,
    outsider: str,
) -> None:
    await log_in_as("admin")
    token = await invite_token(client, outsider)
    hashes = "SELECT password_hash FROM user_credentials ORDER BY user_id"
    before = await query(tenants.admin_url, hashes)

    attack = await accept(client, token, name="Omar", password="chosen by an attacker")  # noqa: S106  # pragma: allowlist secret

    assert attack.status_code == 401
    assert await query(tenants.admin_url, hashes) == before
    assert not any(
        outsider in member
        for member in await query(tenants.admin_url, MEMBERS.format(tenants.org_a))
    )

    # The failed attempt did not use up the invite, and the real owner can accept it.
    assert (await accept(client, token, password=NEW_PASSWORD)).status_code == 200
    assert await query(tenants.admin_url, hashes) == before
    login = await client.post("/auth/login", json={"email": outsider, "password": NEW_PASSWORD})
    assert len(login.json()["detail"]["organizations"]) == 2


async def start_accepting(
    connection: AsyncConnection, admin_url: str, token: str, email: str
) -> None:
    """Accept for an existing account, without committing yet."""
    [user_id] = await query(admin_url, f"SELECT id FROM users WHERE email = '{email}'")  # noqa: S608
    values = {"user_id": user_id, "user_name": None, "password_hash": None}
    accepted = await connection.scalar(ACCEPT_INVITE, {"token_hash": hash_token(token), **values})
    assert accepted is not None


async def test_second_acceptance_waits_and_then_finds_the_invite_used(
    tenants: Tenants,
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    outsider: str,
) -> None:
    await log_in_as("admin")
    token = await invite_token(client, outsider)

    async with app.state.engine.begin() as connection:
        await start_accepting(connection, tenants.admin_url, token, outsider)
        second = asyncio.create_task(accept(client, token, password=NEW_PASSWORD))
        await wait_until_blocked(tenants.admin_url)

    assert (await second).status_code == 400


async def test_inviting_somebody_who_is_just_accepting_leaves_no_open_invite(
    tenants: Tenants,
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    outsider: str,
) -> None:
    await log_in_as("admin")
    token = await invite_token(client, outsider)

    async with app.state.engine.begin() as connection:
        await start_accepting(connection, tenants.admin_url, token, outsider)
        again = asyncio.create_task(invite(client, outsider))
        await wait_until_blocked(tenants.admin_url)

    assert (await again).status_code == 409
    open_invites = "SELECT count(*) FROM invites WHERE accepted_at IS NULL"
    assert await query(tenants.admin_url, open_invites) == [0]


async def test_inviting_again_replaces_the_link_and_the_role(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    first = await invite_token(client, role="admin")
    second = await invite_token(client, role="viewer")

    assert (await accept(client, first, name="Nina", password=NEW_PASSWORD)).status_code == 400
    assert (await accept(client, second, name="Nina", password=NEW_PASSWORD)).status_code == 200
    assert f"{NEW} viewer" in await query(tenants.admin_url, MEMBERS.format(tenants.org_a))


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("UPDATE invites SET expires_at = now()", id="expired"),
        pytest.param(
            "DELETE FROM memberships m USING users u "
            "WHERE u.id = m.user_id AND u.email = 'asha@acme-a.test'",
            id="inviter was removed",
        ),
        pytest.param(
            "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'viewer')",
            id="inviter was demoted",
        ),
        pytest.param(
            # An engineer has every permission of the invited role, but may not invite.
            "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'engineer')",
            id="inviter may no longer invite",
        ),
        pytest.param(
            # Being an admin in another company must not count here.
            "WITH demoted AS (UPDATE memberships SET role_id = "
            "(SELECT id FROM roles WHERE name = 'engineer')) "
            "INSERT INTO memberships (user_id, org_id, role_id) "
            "SELECT u.id, o.id, r.id FROM users u, organizations o, roles r "
            "WHERE u.email = 'asha@acme-a.test' AND o.slug = 'acme-b' AND r.name = 'admin'",
            id="inviter is an admin only in another company",
        ),
        pytest.param(
            # Still allowed to invite, but no longer to give the engineer role.
            "DELETE FROM role_permissions p USING roles r "
            "WHERE r.id = p.role_id AND r.name = 'admin' AND p.permission = 'projects:write'",
            id="inviter lost a permission of the role",
        ),
    ],
)
async def test_invite_that_is_no_longer_valid(
    tenants: Tenants,
    client: AsyncClient,
    log_in_as: LogInAs,
    change: str,
) -> None:
    await log_in_as("admin")
    token = await invite_token(client)
    await query(tenants.admin_url, ALLOW_NO_ADMIN, change)

    assert (await accept(client, token, name="Nina", password=NEW_PASSWORD)).status_code == 400


@pytest.mark.parametrize(
    "body",
    [{"password": NEW_PASSWORD}, {"name": "Nina", "password": "short"}],  # pragma: allowlist secret
)
async def test_new_account_needs_a_name_and_a_long_password(
    tenants: Tenants,
    client: AsyncClient,
    log_in_as: LogInAs,
    body: dict[str, str],
) -> None:
    await log_in_as("admin")
    token = await invite_token(client)

    assert (await accept(client, token, **body)).status_code == 422
    assert (await accept(client, token, name="Nina", password=NEW_PASSWORD)).status_code == 200


@pytest.mark.parametrize("role", ["engineer", "pm", "analyst", "viewer"])
async def test_only_admins_can_invite(client: AsyncClient, log_in_as: LogInAs, role: str) -> None:
    await log_in_as(role)

    assert (await invite(client)).status_code == 403


@pytest.fixture
async def coordinator(tenants: Tenants, client: AsyncClient, log_in_as: LogInAs) -> str:
    """Log in as somebody who may invite, but can do little else. Returns their auth header."""
    await log_in_as("viewer")
    await query(
        tenants.admin_url,
        ALLOW_NO_ADMIN,
        f"INSERT INTO roles (org_id, name) VALUES ('{tenants.org_a}', 'Coordinator')",  # noqa: S608
        "INSERT INTO role_permissions SELECT r.id, p.name FROM roles r, permissions p "
        "WHERE r.name = 'Coordinator' "
        "AND p.name IN ('members:invite', 'projects:read', 'documents:read')",
        "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'Coordinator') "  # noqa: S608
        f"WHERE org_id = '{tenants.org_a}'",
    )
    return client.headers["Authorization"]


async def test_nobody_can_give_a_role_stronger_than_their_own(
    client: AsyncClient, coordinator: str
) -> None:
    assert (await invite(client, role="admin")).status_code == 403
    assert (await invite(client, role="engineer")).status_code == 403
    assert (await invite(client, role="viewer")).status_code == 201


async def test_refuses_members_and_unknown_roles(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    await query(
        tenants.admin_url,
        f"INSERT INTO roles (org_id, name) VALUES ('{tenants.org_b}', 'Legal')",  # noqa: S608
    )
    token = await invite_token(client)
    await accept(client, token, name="Nina", password=NEW_PASSWORD)

    assert (await invite(client, NEW)).status_code == 409
    assert (await invite(client, "x@example.com", role="owner")).status_code == 422
    assert (await invite(client, "x@example.com", role="Legal")).status_code == 422  # not ours


async def test_does_not_reveal_accounts_in_other_companies(
    client: AsyncClient, log_in_as: LogInAs, outsider: str
) -> None:
    await log_in_as("admin")

    known = await invite(client, outsider)
    unknown = await invite(client, NEW)

    assert known.status_code == unknown.status_code == 201
    assert known.json().keys() == unknown.json().keys()


async def test_no_invite_is_saved_while_emails_are_not_set_up(
    app: FastAPI, tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    app.state.mailer = None

    assert (await invite(client)).status_code == 503
    assert await query(tenants.admin_url, "SELECT count(*) FROM invites") == [0]


async def test_failed_email_is_reported_and_the_person_can_be_invited_again(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    mailer_of(client).broken = True
    failed = await invite(client)
    assert failed.status_code == 503
    assert "Invite this person again" in failed.json()["detail"]

    mailer_of(client).broken = False
    token = await invite_token(client)
    assert (await accept(client, token, name="Nina", password=NEW_PASSWORD)).status_code == 200


async def test_email_names_the_inviter_but_not_the_organization(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    """Anybody can sign up and choose a name, so it could carry a message to strangers."""
    await log_in_as("admin")
    await query(tenants.admin_url, "UPDATE organizations SET name = 'See evil.example'")

    await invite(client)

    [(_, message)] = mailer_of(client).sent
    assert "asha@acme-a.test" in message.text
    assert "evil" not in message.subject + message.text


@pytest.fixture
def invite_in_org_a(migrated_database: str, two_orgs: None) -> None:
    run_sql(
        migrated_database,
        "INSERT INTO invites (org_id, email, role_id, token_hash, invited_by, expires_at) "  # noqa: S608
        f"SELECT '{ORG_A}', 'x@example.com', r.id, 'hash', u.id, now() + interval '1 day' "
        "FROM users u, roles r WHERE r.name = 'viewer'",
        "GRANT DELETE ON invites TO app_user",
    )


@pytest.mark.usefixtures("invite_in_org_a")
def test_invites_are_isolated_between_tenants(app_url: str) -> None:
    count = "SELECT count(*) FROM invites"

    assert run_as_app(app_url, ORG_B, count) == [0]
    assert run_as_app(app_url, None, count) == [0]
    assert run_as_app(app_url, ORG_B, "DELETE FROM invites RETURNING id") == []
    assert run_as_app(app_url, ORG_A, count) == [1]


@pytest.mark.usefixtures("invite_in_org_a")
@pytest.mark.parametrize("column", ["accepted_at = NULL", "email = 'y@example.com'"])
def test_app_user_cannot_reopen_or_redirect_an_invite(app_url: str, column: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(app_url, ORG_A, f"UPDATE invites SET {column}")  # noqa: S608


async def test_lists_open_invites_of_this_company_only(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await query(
        tenants.admin_url,
        "INSERT INTO invites (org_id, email, role_id, token_hash, invited_by, expires_at) "  # noqa: S608
        "SELECT m.org_id, 'other@example.com', m.role_id, 'x', m.user_id, now() "
        f"FROM memberships m WHERE m.org_id = '{tenants.org_b}' LIMIT 1",
    )
    await log_in_as("admin")
    await invite(client, "first@example.com", "viewer")
    await invite(client, "second@example.com", "pm")
    accepted = await invite_token(client)
    await accept(client, accepted, name="Nina", password=NEW_PASSWORD)

    response = await client.get("/invites")

    assert [(i["email"], i["role"], i["invited_by"]) for i in response.json()] == [
        ("second@example.com", "pm", "Asha"),
        ("first@example.com", "viewer", "Asha"),
    ]
    assert "token" not in response.text
    page = await client.get("/invites", params={"limit": 1, "offset": 1})
    assert [i["email"] for i in page.json()] == ["first@example.com"]


async def test_cancelled_invite_stops_working(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")
    token = await invite_token(client)
    [open_invite] = (await client.get("/invites")).json()
    url = f"/invites/{open_invite['id']}"

    assert (await client.delete(url)).status_code == 204

    assert (await client.delete(url)).status_code == 404
    assert (await client.get("/invites")).json() == []
    assert (await accept(client, token, name="Nina", password=NEW_PASSWORD)).status_code == 400
    assert (await invite(client)).status_code == 201  # they can be invited again


async def test_accepted_or_foreign_invites_cannot_be_cancelled(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    token = await invite_token(client)
    [open_invite] = (await client.get("/invites")).json()
    await accept(client, token, name="Nina", password=NEW_PASSWORD)
    [foreign] = await query(
        tenants.admin_url,
        "INSERT INTO invites (org_id, email, role_id, token_hash, invited_by, expires_at) "  # noqa: S608
        "SELECT m.org_id, 'other@example.com', m.role_id, 'x', m.user_id, now() "
        f"FROM memberships m WHERE m.org_id = '{tenants.org_b}' LIMIT 1 RETURNING id",
    )

    for invite_id in (open_invite["id"], foreign):
        assert (await client.delete(f"/invites/{invite_id}")).status_code == 404
    assert await query(tenants.admin_url, "SELECT count(*) FROM invites") == [2]


async def test_nobody_can_cancel_or_replace_a_stronger_invite(
    client: AsyncClient, coordinator: str, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await query(
        tenants.admin_url,
        "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'admin') "
        "WHERE user_id = (SELECT id FROM users WHERE name = 'Asha')",
    )
    await log_in_as("admin")
    await invite(client, "boss@example.com", "admin")
    await invite(client, "guest@example.com", "viewer")
    ids = {item["email"]: item["id"] for item in (await client.get("/invites")).json()}
    client.headers["Authorization"] = coordinator

    assert (await client.delete(f"/invites/{ids['boss@example.com']}")).status_code == 403
    assert (await invite(client, "boss@example.com", "viewer")).status_code == 403
    assert (await invite(client, "guest@example.com", "viewer")).status_code == 201
    assert (await client.delete(f"/invites/{ids['guest@example.com']}")).status_code == 204
    left = {item["email"]: item["role"] for item in (await client.get("/invites")).json()}
    assert left == {"boss@example.com": "admin"}


async def test_cancelling_an_invite_that_is_being_accepted(
    tenants: Tenants,
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    outsider: str,
) -> None:
    await log_in_as("admin")
    token = await invite_token(client, outsider)
    [open_invite] = (await client.get("/invites")).json()

    async with app.state.engine.begin() as connection:
        await start_accepting(connection, tenants.admin_url, token, outsider)
        cancel = asyncio.create_task(client.delete(f"/invites/{open_invite['id']}"))
        await wait_until_blocked(tenants.admin_url)

    assert (await cancel).status_code == 404  # too late: the person is a member now
