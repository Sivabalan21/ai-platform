"""Asking to join an organization through its link (needs `make up`)."""

import asyncio
from typing import Any

import pytest
from httpx import AsyncClient

from app.auth import join_requests
from app.auth.accounts import AccountProof, prove_account
from app.auth.join_requests import MAX_OPEN_REQUESTS
from app.tenancy.seed import PASSWORD
from tests.auth.fake_mailer import mailer_of
from tests.auth.join_helpers import NEW, NEW_PASSWORD, ask, confirm_join, sign_up
from tests.tenancy.helpers import ORG_A, ORG_B, Tenants, query, run_as_app, run_sql

EXPIRE = "UPDATE join_requests SET expires_at = now() - interval '1 minute'"
# Everything that a request must not touch before somebody approves it.
ACCOUNTS = (
    "SELECT (SELECT count(*) FROM users) || ' ' || (SELECT count(*) FROM memberships) || ' ' || "
    "(SELECT string_agg(password_hash, ',' ORDER BY user_id) FROM user_credentials)"
)


async def test_asking_gives_no_access(tenants: Tenants, client: AsyncClient, link: str) -> None:
    before = await query(tenants.admin_url, ACCOUNTS)

    response = await ask(client, link, "Nina@Example.com")

    assert response.status_code == 202
    assert response.json() == {"organization": "Acme A", "confirm_email": True}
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
    zero_byte = await ask(client, "a\x00b")
    await client.delete("/join-link")
    switched_off = await ask(client, new_link)

    assert [r.status_code for r in (replaced, unknown, zero_byte, switched_off)] == [400] * 4
    assert replaced.json() == unknown.json() == switched_off.json()
    assert await query(tenants.admin_url, "SELECT count(*) FROM join_requests") == [0]


async def test_link_switched_off_during_the_password_work_is_refused(
    tenants: Tenants, client: AsyncClient, link: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def switch_off_then_prove(*args: Any, **kwargs: Any) -> AccountProof:
        await query(tenants.admin_url, "DELETE FROM join_links")
        return await prove_account(*args, **kwargs)

    monkeypatch.setattr(join_requests, "prove_account", switch_off_then_prove)

    assert (await ask(client, link)).status_code == 400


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


CONFIRMED = "SELECT email_verified_at IS NOT NULL FROM join_requests"


async def test_confirming_needs_the_email_and_the_password(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    """A stranger who typed this address cannot get it confirmed by a careless click."""
    await ask(client, link)
    token = mailer_of(client).newest_token(NEW, "/join/confirm")
    [row] = await query(tenants.admin_url, "SELECT j::text FROM join_requests j")
    assert token not in row  # only its hash is stored

    wrong = await confirm_join(client, password="not what was typed")  # noqa: S106  # pragma: allowlist secret
    unknown = await client.post(
        "/auth/confirm-join", json={"token": "unknown", "password": NEW_PASSWORD}
    )
    assert (wrong.status_code, unknown.status_code) == (401, 400)
    assert await query(tenants.admin_url, CONFIRMED) == [False]

    confirmed = await confirm_join(client)
    assert (confirmed.status_code, confirmed.json()) == (200, {"organization": "Acme A"})
    assert await query(tenants.admin_url, CONFIRMED) == [True]
    assert (await confirm_join(client)).status_code == 400  # works once


async def test_expired_request_cannot_be_confirmed(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    await query(tenants.admin_url, EXPIRE)

    assert (await confirm_join(client)).status_code == 400


async def test_existing_account_gets_no_email(client: AsyncClient, link: str) -> None:
    await sign_up(client, "omar@example.com")
    mailer_of(client).sent.clear()

    response = await ask(client, link, "omar@example.com")

    assert response.json()["confirm_email"] is False
    assert mailer_of(client).sent == []


async def test_only_an_unconfirmed_request_makes_room_for_a_new_one(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    """Otherwise a stranger could block this email for a month."""
    age = "UPDATE join_requests SET created_at = now() - interval '6 minutes'"
    await ask(client, link, password="chosen by a stranger")  # noqa: S106  # pragma: allowlist secret
    assert (await ask(client, link)).status_code == 409  # limits the emails to one person
    await query(tenants.admin_url, age)

    assert (await ask(client, link)).status_code == 202
    assert (await confirm_join(client)).status_code == 200

    await query(tenants.admin_url, age)
    assert (await ask(client, link)).status_code == 409


async def test_failed_email_is_reported_and_can_be_tried_again(
    client: AsyncClient, link: str
) -> None:
    mailer_of(client).broken = True
    assert (await ask(client, link)).status_code == 503

    mailer_of(client).broken = False
    assert (await ask(client, link)).status_code == 202
