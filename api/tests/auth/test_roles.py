"""Custom roles through the API (needs `make up`)."""

import asyncio
from uuid import uuid4

import pytest
from httpx import AsyncClient, Response

from app.auth.permissions import load_permission_file
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import Tenants, query

READ_ONLY = ["documents:read", "projects:read"]


async def create(
    client: AsyncClient, name: str = "Support", permissions: list[str] = READ_ONLY
) -> Response:
    return await client.post("/roles", json={"name": name, "permissions": permissions})


async def role_ids(client: AsyncClient) -> dict[str, str]:
    return {role["name"]: role["id"] for role in (await client.get("/roles")).json()}


async def give_role(tenants: Tenants, member: str, role: str) -> None:
    await query(
        tenants.admin_url,
        f"UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = '{role}') "  # noqa: S608
        f"WHERE org_id = '{tenants.org_a}' "
        f"AND user_id = (SELECT id FROM users WHERE email = '{member}@acme-a.test')",
    )


@pytest.fixture
async def role_manager(tenants: Tenants, client: AsyncClient, log_in_as: LogInAs) -> None:
    """Log in as Emil, whose custom role may manage roles but not projects or members."""
    await log_in_as("admin")
    created = await create(client, "Role manager", ["members:read", "roles:manage", *READ_ONLY])
    assert created.status_code == 201
    await log_in_as("analyst")
    await give_role(tenants, "emil", "Role manager")


async def test_lists_built_in_roles_and_permissions(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    file = load_permission_file()
    await log_in_as("analyst")

    roles = (await client.get("/roles")).json()
    permissions = (await client.get("/permissions")).json()

    assert {role["name"]: role["permissions"] for role in roles} == {
        name: sorted(granted) for name, granted in file.roles.items()
    }
    assert all(role["built_in"] for role in roles)
    assert {item["name"]: item["description"] for item in permissions} == file.permissions


async def test_create_rename_change_and_delete(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")

    created = await create(client)
    role = created.json()
    assert created.status_code == 201
    assert role | {"id": ""} == {
        "id": "",
        "name": "Support",
        "built_in": False,
        "permissions": READ_ONLY,
    }

    url = f"/roles/{role['id']}"
    renamed = (await client.patch(url, json={"name": "Helpdesk"})).json()
    assert (renamed["name"], renamed["permissions"]) == ("Helpdesk", READ_ONLY)
    changed = (await client.patch(url, json={"permissions": ["members:read"]})).json()
    assert (changed["name"], changed["permissions"]) == ("Helpdesk", ["members:read"])
    # The list comes from the database, so this shows that the changes were saved.
    assert changed in (await client.get("/roles")).json()

    assert (await client.delete(url)).status_code == 204
    assert (await client.delete(url)).status_code == 404
    assert "Helpdesk" not in await role_ids(client)


async def test_role_without_permissions_is_allowed(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")

    role = (await create(client, permissions=[])).json()

    assert role["permissions"] == []
    assert role in (await client.get("/roles")).json()


async def test_change_applies_to_members_immediately(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    admin = client.headers["Authorization"]
    role = (await create(client, permissions=["members:read"])).json()
    await log_in_as("analyst")
    await give_role(tenants, "emil", "Support")
    assert (await client.get("/members")).status_code == 200

    await client.patch(
        f"/roles/{role['id']}", json={"permissions": []}, headers={"Authorization": admin}
    )

    assert (await client.get("/members")).status_code == 403


async def test_built_in_roles_cannot_be_changed(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")
    url = f"/roles/{(await role_ids(client))['viewer']}"

    assert (await client.patch(url, json={"name": "Reader"})).status_code == 403
    assert (await client.patch(url, json={"permissions": []})).status_code == 403
    assert (await client.delete(url)).status_code == 403


async def test_another_companys_role_looks_like_it_does_not_exist(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    [legal] = await query(
        tenants.admin_url,
        f"INSERT INTO roles (org_id, name) VALUES ('{tenants.org_b}', 'Legal') RETURNING id",  # noqa: S608
    )
    await log_in_as("admin")

    assert "Legal" not in await role_ids(client)
    for role_id in (legal, uuid4()):
        patched = await client.patch(f"/roles/{role_id}", json={"name": "Mine"})
        deleted = await client.delete(f"/roles/{role_id}")
        assert (patched.status_code, deleted.status_code) == (404, 404)
        assert patched.json() == deleted.json() == {"detail": "Role not found"}
    assert (await create(client, "Legal")).status_code == 201  # the name is free for us


async def test_names_must_be_unique_and_not_built_in(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    await create(client)
    other = (await create(client, "Other")).json()

    for name in ("Support", "sUPPORT", " Support ", "admin", "Viewer"):
        assert (await create(client, name)).status_code == 409, name
        renamed = await client.patch(f"/roles/{other['id']}", json={"name": name})
        assert renamed.status_code == 409, name
    # Changing only the capitals of a role's own name is fine.
    assert (await client.patch(f"/roles/{other['id']}", json={"name": "OTHER"})).status_code == 200


@pytest.mark.parametrize(
    "body", [{}, {"permissions": ["everything"]}, {"name": ""}, {"name": None, "permissions": None}]
)
async def test_invalid_changes_are_refused(
    client: AsyncClient, log_in_as: LogInAs, body: dict[str, object]
) -> None:
    await log_in_as("admin")
    role = (await create(client)).json()

    assert (await client.patch(f"/roles/{role['id']}", json=body)).status_code == 422


@pytest.mark.usefixtures("role_manager")
async def test_nobody_can_create_a_role_stronger_than_their_own(client: AsyncClient) -> None:
    assert (await create(client, "Weak", READ_ONLY)).status_code == 201
    assert (await create(client, "Strong", ["projects:write"])).status_code == 403


@pytest.mark.usefixtures("role_manager")
async def test_nobody_can_strengthen_a_role_beyond_their_own(client: AsyncClient) -> None:
    """Including the role they have themselves."""
    weak = (await create(client, "Weak", READ_ONLY)).json()["id"]
    own = (await role_ids(client))["Role manager"]
    stronger = {"permissions": ["roles:manage", "members:manage"]}

    assert (await client.patch(f"/roles/{weak}", json=stronger)).status_code == 403
    assert (await client.patch(f"/roles/{own}", json=stronger)).status_code == 403


async def test_nobody_can_weaken_or_delete_a_role_stronger_than_their_own(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs, role_manager: None
) -> None:
    emil = client.headers["Authorization"]
    await log_in_as("admin")
    strong = (await create(client, "Strong", ["projects:write"])).json()["id"]
    client.headers["Authorization"] = emil

    weaken = await client.patch(f"/roles/{strong}", json={"permissions": []})
    assert weaken.status_code == 403
    assert (await client.patch(f"/roles/{strong}", json={"name": "x"})).status_code == 403
    assert (await client.delete(f"/roles/{strong}")).status_code == 403


async def test_role_in_use_cannot_be_deleted(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    role = (await create(client)).json()
    url = f"/roles/{role['id']}"

    await give_role(tenants, "ben", "Support")
    assert (await client.delete(url)).status_code == 409
    await give_role(tenants, "ben", "engineer")

    await client.post("/invites", json={"email": "nina@example.com", "role": "Support"})
    assert (await client.delete(url)).status_code == 409

    # An accepted invite is only history.
    await query(tenants.admin_url, "UPDATE invites SET accepted_at = now()")
    assert (await client.delete(url)).status_code == 204
    assert await query(tenants.admin_url, "SELECT role_id FROM invites") == [None]


async def test_simultaneous_changes_leave_one_complete_result(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    role = (await create(client)).json()
    wanted = [["members:read", "projects:read"], ["documents:read", "documents:write"]] * 2

    responses = await asyncio.gather(
        *(client.patch(f"/roles/{role['id']}", json={"permissions": names}) for names in wanted)
    )

    assert {response.status_code for response in responses} == {200}
    [saved] = [r for r in (await client.get("/roles")).json() if r["id"] == role["id"]]
    assert saved["permissions"] in wanted
