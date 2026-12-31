"""Changing and removing members (needs `make up`)."""

import asyncio
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.tenancy.current_org import set_current_org
from app.tenancy.seed import PASSWORD
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import Tenants, query, wait_until_blocked


async def member_ids(client: AsyncClient) -> dict[str, str]:
    return {member["name"]: member["user_id"] for member in (await client.get("/members")).json()}


async def test_role_change_applies_to_the_next_request(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("viewer")  # Fatima or Goran
    viewer = client.headers["Authorization"]
    viewer_id = (await client.get("/auth/me")).json()["user_id"]
    await log_in_as("admin")

    changed = await client.patch(f"/members/{viewer_id}", json={"role": "analyst"})

    assert changed.status_code == 200
    assert (changed.json()["user_id"], changed.json()["role"]) == (viewer_id, "analyst")
    me = await client.get("/auth/me", headers={"Authorization": viewer})
    assert me.json()["role"] == "analyst"


async def test_role_change_affects_only_this_company_and_person(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    roles = (
        "SELECT o.slug || ' ' || u.name || ' ' || r.name FROM memberships m "
        "JOIN users u ON u.id = m.user_id JOIN organizations o ON o.id = m.org_id "
        "JOIN roles r ON r.id = m.role_id"
    )
    before = set(await query(tenants.admin_url, roles))
    await log_in_as("admin")

    dana = (await member_ids(client))["Dana"]  # also a viewer in acme-b
    await client.patch(f"/members/{dana}", json={"role": "pm"})

    after = set(await query(tenants.admin_url, roles))
    assert after - before == {"acme-a Dana pm"}
    assert before - after == {"acme-a Dana engineer"}


async def test_removed_member_loses_access_here_but_keeps_their_account(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    login = {"email": "dana@consultant.test", "password": PASSWORD}
    here = (
        await client.post("/auth/login", json={**login, "organization_id": str(tenants.org_a)})
    ).json()
    await log_in_as("admin")
    dana = (await member_ids(client))["Dana"]

    assert (await client.delete(f"/members/{dana}")).status_code == 204
    assert (await client.delete(f"/members/{dana}")).status_code == 404

    token = {"Authorization": f"Bearer {here['access_token']}"}
    assert (await client.get("/auth/me", headers=token)).status_code == 401
    refresh = {"refresh_token": here["refresh_token"]}
    assert (await client.post("/auth/refresh", json=refresh)).status_code == 401
    # Only acme-b is left, so there is nothing to choose any more.
    again = await client.post("/auth/login", json=login)
    assert again.json()["organization_id"] == str(tenants.org_b)


async def test_removing_a_member_cancels_open_invites_to_them(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await query(
        tenants.admin_url,
        "INSERT INTO invites (org_id, email, role_id, token_hash, invited_by, expires_at) "
        "SELECT m.org_id, e.email, m.role_id, m.org_id || e.email, m.user_id, "
        "now() + interval '1 day' "
        "FROM memberships m JOIN users u ON u.id = m.user_id, "
        "(VALUES ('dana@consultant.test'), ('nina@example.com')) AS e (email) "
        "WHERE u.name IN ('Asha', 'Hana')",
    )
    await log_in_as("admin")
    dana = (await member_ids(client))["Dana"]

    await client.delete(f"/members/{dana}")

    left = "SELECT o.slug || ' ' || i.email FROM invites i JOIN organizations o ON o.id = i.org_id"
    assert set(await query(tenants.admin_url, left)) == {
        "acme-a nina@example.com",
        "acme-b nina@example.com",
        "acme-b dana@consultant.test",
    }


async def test_last_admin_cannot_leave_or_be_demoted(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    ids = await member_ids(client)
    asha = f"/members/{ids['Asha']}"

    assert (await client.patch(asha, json={"role": "viewer"})).status_code == 409
    assert (await client.delete(asha)).status_code == 409
    assert (await client.patch(asha, json={"role": "admin"})).status_code == 200  # no change

    await client.patch(f"/members/{ids['Ben']}", json={"role": "admin"})
    assert (await client.patch(asha, json={"role": "viewer"})).status_code == 200


@pytest.mark.parametrize("change", ["demote", "remove"])
async def test_two_admins_acting_on_each_other_leave_one(
    tenants: Tenants, app: FastAPI, client: AsyncClient, log_in_as: LogInAs, change: str
) -> None:
    """The first change is held open, so the two overlap every time."""
    await log_in_as("admin")
    ids = await member_ids(client)
    await client.patch(f"/members/{ids['Ben']}", json={"role": "admin"})
    first = {
        "demote": "UPDATE memberships SET role_id = "
        "(SELECT id FROM roles WHERE org_id IS NULL AND name = 'viewer') WHERE user_id = :ben",
        "remove": "DELETE FROM memberships WHERE user_id = :ben",
    }[change]

    async with app.state.engine.begin() as connection:
        await set_current_org(connection, tenants.org_a)
        await connection.execute(text(first), {"ben": ids["Ben"]})
        if change == "demote":
            request = client.patch(f"/members/{ids['Asha']}", json={"role": "viewer"})
        else:
            request = client.delete(f"/members/{ids['Asha']}")
        second = asyncio.create_task(request)
        await wait_until_blocked(tenants.admin_url)

    assert (await second).status_code == 409
    assert (await client.get("/auth/me")).json()["role"] == "admin"


async def test_admins_of_another_company_or_custom_roles_do_not_count(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    ids = await member_ids(client)
    everything = [item["name"] for item in (await client.get("/permissions")).json()]
    await client.post("/roles", json={"name": "Owner", "permissions": everything})
    await client.patch(f"/members/{ids['Ben']}", json={"role": "Owner"})

    assert (await client.delete(f"/members/{ids['Asha']}")).status_code == 409


async def test_nobody_can_act_on_someone_stronger_or_give_a_stronger_role(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    ids = await member_ids(client)
    permissions = ["members:read", "members:manage", "projects:read", "documents:read"]
    await client.post("/roles", json={"name": "HR", "permissions": permissions})
    await log_in_as("analyst")
    hr = client.headers["Authorization"]
    await log_in_as("admin")
    await client.patch(f"/members/{ids['Emil']}", json={"role": "HR"})
    client.headers["Authorization"] = hr

    for stronger in ("Asha", "Ben"):
        url = f"/members/{ids[stronger]}"
        assert (await client.patch(url, json={"role": "viewer"})).status_code == 403
        assert (await client.delete(url)).status_code == 403
    for target in ("Fatima", "Emil"):  # Emil is the caller
        promoted = await client.patch(f"/members/{ids[target]}", json={"role": "admin"})
        assert promoted.status_code == 403
    assert (await client.delete(f"/members/{ids['Fatima']}")).status_code == 204


async def test_people_outside_the_company_look_like_they_do_not_exist(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    [hana] = await query(tenants.admin_url, "SELECT id FROM users WHERE name = 'Hana'")
    await log_in_as("admin")

    for user_id in (hana, uuid4()):
        changed = await client.patch(f"/members/{user_id}", json={"role": "viewer"})
        removed = await client.delete(f"/members/{user_id}")
        assert (changed.status_code, removed.status_code) == (404, 404)
        assert changed.json() == removed.json() == {"detail": "Member not found"}


async def test_unknown_role_is_refused(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")
    ben = (await member_ids(client))["Ben"]

    assert (await client.patch(f"/members/{ben}", json={"role": "owner"})).status_code == 422


async def test_deleting_a_whole_organization_is_still_possible(tenants: Tenants) -> None:
    await query(tenants.admin_url, f"DELETE FROM organizations WHERE id = '{tenants.org_a}'")  # noqa: S608

    assert await query(tenants.admin_url, "SELECT DISTINCT org_id FROM memberships") == [
        tenants.org_b
    ]


async def test_last_admins_account_cannot_be_deleted(tenants: Tenants) -> None:
    """Hana is an admin too, but of the other company. The admin login sees both."""
    with pytest.raises(IntegrityError, match="at least one admin"):
        await query(tenants.admin_url, "DELETE FROM users WHERE name = 'Asha'")
