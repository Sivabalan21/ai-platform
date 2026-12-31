"""Asking to join an organization through its link (needs `make up`)."""

import asyncio

import pytest
from httpx import AsyncClient, Response

from app.auth.join_requests import MAX_OPEN_REQUESTS
from app.tenancy.seed import PASSWORD
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import ORG_A, ORG_B, Tenants, query, run_as_app, run_sql

NEW = "nina@example.com"
NEW_PASSWORD = "a long test phrase"  # noqa: S105  # pragma: allowlist secret
EXPIRE = "UPDATE join_requests SET expires_at = now() - interval '1 minute'"
# Everything that a request must not touch before somebody approves it.
ACCOUNTS = (
    "SELECT (SELECT count(*) FROM users) || ' ' || (SELECT count(*) FROM memberships) || ' ' || "
    "(SELECT string_agg(password_hash, ',' ORDER BY user_id) FROM user_credentials)"
)


@pytest.fixture
async def link(client: AsyncClient, log_in_as: LogInAs) -> str:
    """The join link of acme-a. The client stays logged in as its admin."""
    await log_in_as("admin")
    return str((await client.post("/join-link")).json()["token"])


async def ask(
    client: AsyncClient, link: str, email: str = NEW, password: str = NEW_PASSWORD
) -> Response:
    body = {"token": link, "email": email, "name": "Nina", "password": password}
    return await client.post("/auth/join-requests", json=body)


async def sign_up(client: AsyncClient, email: str) -> None:
    body = {"organization_name": "Own", "name": "Omar", "email": email, "password": NEW_PASSWORD}
    assert (await client.post("/auth/signup", json=body)).status_code == 201


async def test_asking_gives_no_access(tenants: Tenants, client: AsyncClient, link: str) -> None:
    before = await query(tenants.admin_url, ACCOUNTS)

    response = await ask(client, link, "Nina@Example.com")

    assert response.status_code == 202
    assert response.json().keys() == {"organization"}
    stored = "SELECT email || ' ' || status || ' ' || org_id FROM join_requests"
    assert await query(tenants.admin_url, stored) == [f"{NEW} pending {tenants.org_a}"]
    assert await query(tenants.admin_url, ACCOUNTS) == before
    login = await client.post("/auth/login", json={"email": NEW, "password": NEW_PASSWORD})
    assert login.status_code == 401


async def test_the_password_is_stored_only_as_a_hash(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)

    [password_hash] = await query(tenants.admin_url, "SELECT password_hash FROM join_requests")
    assert password_hash.startswith("$argon2id$")


async def test_old_unknown_and_switched_off_links_are_refused(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    new_link = (await client.post("/join-link")).json()["token"]
    replaced = await ask(client, link)
    unknown = await ask(client, "made-up")
    await client.delete("/join-link")
    switched_off = await ask(client, new_link)

    assert [r.status_code for r in (replaced, unknown, switched_off)] == [400, 400, 400]
    assert replaced.json() == unknown.json() == switched_off.json()
    assert await query(tenants.admin_url, "SELECT count(*) FROM join_requests") == [0]


async def test_existing_account_needs_its_own_password(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await sign_up(client, "omar@example.com")
    before = await query(tenants.admin_url, ACCOUNTS)

    attack = await ask(client, link, "omar@example.com", "chosen by an attacker")
    assert attack.status_code == 401
    assert await query(tenants.admin_url, "SELECT count(*) FROM join_requests") == [0]

    assert (await ask(client, link, "omar@example.com")).status_code == 202
    linked = "SELECT u.email FROM join_requests j JOIN users u ON u.id = j.user_id"
    assert await query(tenants.admin_url, linked) == ["omar@example.com"]
    assert await query(tenants.admin_url, "SELECT password_hash FROM join_requests") == [None]
    assert await query(tenants.admin_url, ACCOUNTS) == before


async def test_short_password_and_existing_member_are_refused(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    rename = "UPDATE users SET email = 'ben@example.com' WHERE email = 'ben@acme-a.test'"
    await query(tenants.admin_url, rename)  # .test addresses are not accepted as input

    assert (await ask(client, link, password="short")).status_code == 422  # noqa: S106  # pragma: allowlist secret
    member = await ask(client, link, "ben@example.com", PASSWORD)
    assert member.status_code == 409
    assert member.json()["detail"] == "You are already a member"


async def test_second_request_never_replaces_the_first(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    responses = await asyncio.gather(*(ask(client, link) for _ in range(3)))
    assert sorted(response.status_code for response in responses) == [202, 409, 409]
    first = await query(tenants.admin_url, "SELECT password_hash FROM join_requests")

    second = await ask(client, link, password="another long phrase")  # noqa: S106  # pragma: allowlist secret

    assert second.status_code == 409
    assert await query(tenants.admin_url, "SELECT password_hash FROM join_requests") == first


async def test_expired_request_is_deleted_and_can_be_sent_again(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    await ask(client, link, "other@example.com")
    await query(tenants.admin_url, EXPIRE)

    assert (await ask(client, link)).status_code == 202
    # The expired request of somebody else is gone too, and so is its password hash.
    assert await query(tenants.admin_url, "SELECT email FROM join_requests") == [NEW]


async def test_person_who_got_an_account_meanwhile_can_ask_again(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    await sign_up(client, NEW)

    assert (await ask(client, link)).status_code == 202
    has_account = "SELECT user_id IS NOT NULL FROM join_requests"
    assert await query(tenants.admin_url, has_account) == [True]


async def test_open_requests_are_limited_per_organization(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    fill = (
        "INSERT INTO join_requests (org_id, email, name, password_hash, expires_at) "  # noqa: S608
        "SELECT '{}', n || '@example.com', 'N', 'x', now() + interval '1 day' "
        "FROM generate_series(1, {}) n"
    )
    await query(tenants.admin_url, fill.format(tenants.org_b, MAX_OPEN_REQUESTS))
    await query(tenants.admin_url, fill.format(tenants.org_a, MAX_OPEN_REQUESTS - 1))

    assert (await ask(client, link)).status_code == 202
    assert (await ask(client, link, "late@example.com")).status_code == 429


@pytest.mark.usefixtures("two_orgs")
def test_requests_are_isolated_between_tenants(migrated_database: str, app_url: str) -> None:
    run_sql(
        migrated_database,
        "INSERT INTO join_requests (org_id, email, name, password_hash, expires_at) VALUES "  # noqa: S608
        f"('{ORG_A}', 'a@x.test', 'A', 'x', now()), ('{ORG_B}', 'b@x.test', 'B', 'x', now())",
    )

    emails = "SELECT email FROM join_requests"
    assert run_as_app(app_url, ORG_A, emails) == ["a@x.test"]
    assert run_as_app(app_url, None, emails) == []
    assert run_as_app(app_url, ORG_A, "DELETE FROM join_requests RETURNING email") == ["a@x.test"]
    assert run_sql(migrated_database, emails) == ["b@x.test"]
