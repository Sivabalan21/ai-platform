"""Listing, approving and rejecting requests to join (needs `make up`)."""

import pytest
from httpx import AsyncClient, Response

from tests.auth.conftest import LogInAs
from tests.auth.join_helpers import (
    NEW,
    NEW_PASSWORD,
    ask,
    ask_and_confirm,
    confirm_join,
    sign_up,
)
from tests.tenancy.helpers import Tenants, query

EXPIRE = "UPDATE join_requests SET expires_at = now() - interval '1 minute'"
STORED = "SELECT status || ' ' || (password_hash IS NULL) FROM join_requests"


async def request_id(client: AsyncClient) -> str:
    [waiting] = (await client.get("/join-requests")).json()
    return str(waiting["id"])


async def approve(client: AsyncClient, waiting: str, role: str = "engineer") -> Response:
    return await client.post(f"/join-requests/{waiting}/approve", json={"role": role})


async def log_in(client: AsyncClient, email: str = NEW) -> Response:
    return await client.post("/auth/login", json={"email": email, "password": NEW_PASSWORD})


async def test_list_shows_what_an_admin_needs_and_no_secrets(
    client: AsyncClient, link: str
) -> None:
    await sign_up(client, "omar@example.com")
    await ask(client, link)
    await ask(client, link, "omar@example.com")

    response = await client.get("/join-requests")

    fields = ("email", "name", "has_account", "email_verified")
    shown = [tuple(r[field] for field in fields) for r in response.json()]
    # Omar has shown the password of his account, so he does not need to confirm anything.
    assert shown == [(NEW, "Nina", False, False), ("omar@example.com", "Nina", True, True)]
    await confirm_join(client)
    assert [r["email_verified"] for r in (await client.get("/join-requests")).json()] == [True] * 2
    assert "argon2" not in response.text
    page = await client.get("/join-requests", params={"limit": 1, "offset": 1})
    assert [r["email"] for r in page.json()] == ["omar@example.com"]


async def test_approved_person_can_log_in_with_the_given_role(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask_and_confirm(client, link)
    waiting = await request_id(client)

    response = await approve(client, waiting, "analyst")

    assert response.status_code == 200
    assert response.json() == {"email": NEW, "role": "analyst"}
    login = await log_in(client)
    assert login.json()["organization_id"] == str(tenants.org_a)
    members = (await client.get("/members")).json()
    assert [m["role"] for m in members if m["name"] == "Nina"] == ["analyst"]
    # The request is answered: its hash is gone, and it is known who approved it.
    assert await query(tenants.admin_url, STORED) == ["approved true"]
    decided_by = "SELECT u.name FROM join_requests j JOIN users u ON u.id = j.decided_by"
    assert await query(tenants.admin_url, decided_by) == ["Asha"]
    assert (await client.get("/join-requests")).json() == []
    assert (await approve(client, waiting)).status_code == 404


async def test_approving_an_existing_account_keeps_its_password_and_name(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await sign_up(client, "omar@example.com")
    account = (
        "SELECT u.name || c.password_hash FROM users u JOIN user_credentials c "
        "ON c.user_id = u.id WHERE u.email = 'omar@example.com'"
    )
    before = await query(tenants.admin_url, account)
    await ask(client, link, "omar@example.com")

    assert (await approve(client, await request_id(client))).status_code == 200

    assert await query(tenants.admin_url, account) == before
    login = await log_in(client, "omar@example.com")
    assert len(login.json()["detail"]["organizations"]) == 2


async def test_rejected_person_gets_no_access_but_may_ask_again(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    waiting = await request_id(client)

    assert (await client.post(f"/join-requests/{waiting}/reject")).status_code == 204

    assert await query(tenants.admin_url, STORED) == ["rejected true"]
    assert (await log_in(client)).status_code == 401
    assert (await approve(client, waiting)).status_code == 404
    assert (await ask(client, link)).status_code == 202


async def test_cannot_approve_when_the_email_got_an_account_meanwhile(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    """Whoever sent the request may not be the person who owns the account."""
    await ask(client, link, password="chosen by an attacker")  # noqa: S106  # pragma: allowlist secret
    await confirm_join(client, password="chosen by an attacker")  # noqa: S106  # pragma: allowlist secret
    await sign_up(client, NEW)

    response = await approve(client, await request_id(client))

    assert response.status_code == 409
    assert (await log_in(client)).status_code == 200  # still the owner's own password
    in_org_a = f"SELECT count(*) FROM memberships WHERE org_id = '{tenants.org_a}'"  # noqa: S608
    members = len((await client.get("/members")).json())
    assert await query(tenants.admin_url, in_org_a) == [members]
    assert await query(tenants.admin_url, STORED) == ["pending false"]


async def test_cannot_approve_when_the_account_changed_its_email(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    """The admin would approve an address that no longer belongs to this person."""
    await sign_up(client, "omar@example.com")
    await ask(client, link, "omar@example.com")
    change = "UPDATE users SET email = 'new@example.com' WHERE email = 'omar@example.com'"
    await query(tenants.admin_url, change)

    assert (await approve(client, await request_id(client))).status_code == 409


async def test_removing_a_member_also_deletes_their_open_request(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await sign_up(client, "omar@example.com")
    await ask(client, link, "omar@example.com")
    await ask(client, link)  # somebody else's request must stay
    await query(
        tenants.admin_url,
        "INSERT INTO memberships (user_id, org_id, role_id) "  # noqa: S608
        f"SELECT u.id, '{tenants.org_a}', r.id FROM users u, roles r "
        "WHERE u.email = 'omar@example.com' AND r.name = 'viewer'",
    )
    members = (await client.get("/members")).json()
    [omar] = [m["user_id"] for m in members if m["name"] == "Omar"]

    assert (await client.delete(f"/members/{omar}")).is_success

    assert [r["email"] for r in (await client.get("/join-requests")).json()] == [NEW]


async def test_expired_request_cannot_be_answered(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    waiting = await request_id(client)
    await query(tenants.admin_url, EXPIRE)

    assert (await client.get("/join-requests")).json() == []
    assert (await approve(client, waiting)).status_code == 404
    assert (await client.post(f"/join-requests/{waiting}/reject")).status_code == 404


async def test_one_organization_cannot_answer_the_requests_of_another(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    await ask(client, link)
    waiting = await request_id(client)
    await query(tenants.admin_url, f"UPDATE join_requests SET org_id = '{tenants.org_b}'")  # noqa: S608

    assert (await client.get("/join-requests")).json() == []
    assert (await approve(client, waiting)).status_code == 404
    assert (await client.post(f"/join-requests/{waiting}/reject")).status_code == 404
    # The functions check it themselves, also when the API's own check is missing.
    direct = (
        "SELECT approve_join_request(j.id, r.id, u.id) || ' ' || reject_join_request(j.id, u.id) "
        "FROM join_requests j, roles r, users u WHERE r.name = 'viewer' LIMIT 1"
    )
    as_org_a = f"SET app.current_org = '{tenants.org_a}'"
    assert await query(tenants.admin_url, as_org_a, direct) == ["not_open false"]
    assert await query(tenants.admin_url, STORED) == ["pending false"]


@pytest.fixture
async def coordinator(client: AsyncClient, log_in_as: LogInAs, link: str) -> None:
    """Log in as Emil, who may invite but is weaker than an admin. Nina's request is open."""
    await ask_and_confirm(client, link)
    permissions = ["members:invite", "projects:read", "documents:read"]
    await client.post("/roles", json={"name": "Coordinator", "permissions": permissions})
    members = (await client.get("/members")).json()
    [emil] = [m["user_id"] for m in members if m["name"] == "Emil"]
    admin = client.headers["Authorization"]
    await log_in_as("analyst")
    token = client.headers["Authorization"]
    client.headers["Authorization"] = admin
    changed = await client.patch(f"/members/{emil}", json={"role": "Coordinator"})
    assert changed.is_success
    client.headers["Authorization"] = token


@pytest.mark.usefixtures("coordinator")
async def test_nobody_can_approve_with_a_stronger_role_than_their_own(client: AsyncClient) -> None:
    waiting = await request_id(client)

    assert (await approve(client, waiting, "admin")).status_code == 403
    assert (await approve(client, waiting, "owner")).status_code == 422
    assert (await approve(client, waiting, "viewer")).status_code == 200


async def test_approving_cannot_cancel_a_stronger_invite(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs, coordinator: None
) -> None:
    emil = client.headers["Authorization"]
    await log_in_as("admin")
    await client.post("/invites", json={"email": NEW, "role": "admin"})
    client.headers["Authorization"] = emil

    assert (await approve(client, await request_id(client), "viewer")).status_code == 403
    assert await query(tenants.admin_url, "SELECT email FROM invites") == [NEW]


async def test_nobody_is_approved_before_confirming_their_email(
    tenants: Tenants, client: AsyncClient, link: str
) -> None:
    """Otherwise somebody could type a colleague's email and be let in under their name."""
    await ask(client, link)
    waiting = await request_id(client)

    refused = await approve(client, waiting)

    assert refused.status_code == 409
    assert refused.json()["detail"] == "This person has not confirmed their email yet"
    assert await query(tenants.admin_url, STORED) == ["pending false"]
    assert (await log_in(client)).status_code == 401
    await confirm_join(client)
    assert (await approve(client, waiting)).status_code == 200


async def test_unconfirmed_request_can_be_rejected(client: AsyncClient, link: str) -> None:
    await ask(client, link)

    url = f"/join-requests/{await request_id(client)}/reject"
    assert (await client.post(url)).status_code == 204
    assert (await confirm_join(client)).status_code == 400
