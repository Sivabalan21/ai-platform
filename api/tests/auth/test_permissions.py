"""The role matrix, and routes that require a permission (needs `make up`)."""

from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
from httpx import AsyncClient

from app.auth.permissions import load_permission_file, require_permission
from app.auth.tokens import create_access_token
from app.core.config import Settings
from tests.tenancy.helpers import Tenants, query, run_sql

type LogInAs = Callable[[str], Awaitable[None]]

GIVE_ROLE = "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = '{}')"


@pytest.fixture
def log_in_as(tenants: Tenants, client: AsyncClient, settings: Settings) -> LogInAs:
    """Make the client send a token for somebody with this role in acme-a."""

    async def send_token_for(role: str) -> None:
        [user_id, *_] = await query(
            tenants.admin_url,
            "SELECT m.user_id FROM memberships m JOIN roles r ON r.id = m.role_id "  # noqa: S608
            f"WHERE m.org_id = '{tenants.org_a}' AND r.name = '{role}'",
        )
        token = create_access_token(
            settings.secret_key, user_id=UUID(str(user_id)), org_id=tenants.org_a
        )
        client.headers["Authorization"] = f"Bearer {token}"

    return send_token_for


def test_file_uses_only_permissions_that_it_describes() -> None:
    file = load_permission_file()

    for role, permissions in file.roles.items():
        assert set(permissions) <= set(file.permissions), role
        assert len(permissions) == len(set(permissions)), role
    assert set(file.roles["admin"]) == set(file.permissions)


def test_database_matches_the_file(migrated_database: str) -> None:
    file = load_permission_file()

    names = run_sql(migrated_database, "SELECT name FROM permissions")
    pairs = run_sql(
        migrated_database,
        "SELECT r.name || ' ' || p.permission FROM role_permissions p "
        "JOIN roles r ON r.id = p.role_id",
    )
    roles = run_sql(migrated_database, "SELECT name FROM roles WHERE org_id IS NULL")

    assert set(names) == set(file.permissions)
    assert set(roles) == set(file.roles)
    assert set(pairs) == {f"{role} {name}" for role, names in file.roles.items() for name in names}


def test_misspelled_permission_fails_when_the_route_is_defined() -> None:
    with pytest.raises(ValueError, match="unknown permission: members:raed"):
        require_permission("members:raed")


@pytest.mark.parametrize(
    ("role", "status"),
    [("admin", 200), ("engineer", 200), ("pm", 200), ("analyst", 200), ("viewer", 403)],
)
async def test_role_decides_who_can_list_members(
    client: AsyncClient, log_in_as: LogInAs, role: str, status: int
) -> None:
    await log_in_as(role)

    response = await client.get("/members")

    assert response.status_code == status
    if status == 403:
        assert response.json() == {"detail": "This needs the members:read permission"}


async def test_members_of_other_orgs_are_not_listed(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")

    members = (await client.get("/members")).json()

    assert [member["name"] for member in members] == [
        "Asha",
        "Ben",
        "Chen",
        "Dana",
        "Divya",
        "Emil",
        "Fatima",
        "Goran",
    ]
    # Dana is a viewer in the other company. That role must not show up here.
    assert {m["role"] for m in members if m["name"] == "Dana"} == {"engineer"}


async def test_members_come_in_pages(client: AsyncClient, log_in_as: LogInAs) -> None:
    await log_in_as("admin")

    page = await client.get("/members", params={"limit": 2, "offset": 1})

    assert [member["name"] for member in page.json()] == ["Ben", "Chen"]
    assert (await client.get("/members", params={"limit": 201})).status_code == 422


async def test_demotion_applies_to_the_next_request(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    assert (await client.get("/members")).status_code == 200

    await query(tenants.admin_url, GIVE_ROLE.format("viewer"))

    assert (await client.get("/members")).status_code == 403


async def test_custom_role_works_without_changing_the_route(
    tenants: Tenants, client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("viewer")
    await query(
        tenants.admin_url,
        f"INSERT INTO roles (org_id, name) VALUES ('{tenants.org_a}', 'Support')",  # noqa: S608
        GIVE_ROLE.format("Support") + f" WHERE org_id = '{tenants.org_a}'",
    )
    assert (await client.get("/members")).status_code == 403  # the role has no permissions yet

    await query(
        tenants.admin_url,
        "INSERT INTO role_permissions SELECT id, 'members:read' FROM roles WHERE name = 'Support'",
    )

    assert (await client.get("/members")).status_code == 200
