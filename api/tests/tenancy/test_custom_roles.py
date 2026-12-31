"""A custom role belongs to one organization; built-in roles are shared (needs `make up`)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.tenancy.helpers import ORG_A, ORG_B, run_as_app, run_sql

BUILT_IN = {"admin", "engineer", "pm", "analyst", "viewer"}


@pytest.fixture
def custom_roles(migrated_database: str, two_orgs: None) -> None:
    """One custom role in each organization, each with one permission."""
    run_sql(
        migrated_database,
        f"INSERT INTO roles (org_id, name) VALUES ('{ORG_A}', 'Support'), ('{ORG_B}', 'Legal')",  # noqa: S608
        "INSERT INTO permissions (name) VALUES ('test:read')",
        "INSERT INTO role_permissions SELECT id, 'test:read' FROM roles WHERE org_id IS NOT NULL",
    )


@pytest.mark.usefixtures("custom_roles")
def test_each_org_sees_built_in_roles_and_only_its_own(app_url: str) -> None:
    query = "SELECT name FROM roles"

    assert set(run_as_app(app_url, ORG_A, query)) == BUILT_IN | {"Support"}
    assert set(run_as_app(app_url, ORG_B, query)) == BUILT_IN | {"Legal"}
    assert set(run_as_app(app_url, None, query)) == BUILT_IN


@pytest.mark.usefixtures("custom_roles")
def test_role_permissions_follow_the_role(app_url: str) -> None:
    query = (
        "SELECT r.name FROM role_permissions p LEFT JOIN roles r ON r.id = p.role_id "
        "WHERE p.permission = 'test:read'"
    )

    assert run_as_app(app_url, ORG_A, query) == ["Support"]
    assert run_as_app(app_url, ORG_B, query) == ["Legal"]
    assert run_as_app(app_url, None, query) == []


@pytest.mark.usefixtures("custom_roles", "membership_writes")
def test_member_can_have_own_custom_role_but_not_another_orgs(
    migrated_database: str, app_url: str
) -> None:
    ids = run_sql(migrated_database, "SELECT id FROM roles WHERE org_id IS NOT NULL ORDER BY name")
    legal_of_b, support_of_a = ids
    give_role = "UPDATE memberships SET role_id = '{}' RETURNING role_id"

    assert run_as_app(app_url, ORG_A, give_role.format(support_of_a)) == [support_of_a]
    with pytest.raises(IntegrityError, match="does not belong to this organization"):
        run_as_app(app_url, ORG_A, give_role.format(legal_of_b))
    # Admin skips row-level security, so only the trigger can stop this one.
    with pytest.raises(IntegrityError, match="does not belong to this organization"):
        run_sql(migrated_database, give_role.format(legal_of_b))


@pytest.mark.usefixtures("custom_roles")
@pytest.mark.parametrize("org", ["NULL", f"'{ORG_A}'"])
def test_role_names_are_unique_within_an_org_and_among_built_in_roles(
    migrated_database: str, org: str
) -> None:
    name = "admin" if org == "NULL" else "Support"

    with pytest.raises(IntegrityError, match="uq_roles_org_id"):
        run_sql(migrated_database, f"INSERT INTO roles (org_id, name) VALUES ({org}, '{name}')")  # noqa: S608


@pytest.mark.usefixtures("two_orgs")
def test_existing_members_keep_their_role(migrated_database: str, alembic_config: Config) -> None:
    command.downgrade(alembic_config, "0002")
    assert run_sql(migrated_database, "SELECT role FROM memberships") == ["admin"]

    command.upgrade(alembic_config, "head")
    role = "SELECT r.name FROM memberships m JOIN roles r ON r.id = m.role_id"
    assert run_sql(migrated_database, role) == ["admin"]


@pytest.mark.usefixtures("custom_roles")
def test_downgrade_refuses_to_lose_custom_roles(
    migrated_database: str, alembic_config: Config
) -> None:
    with pytest.raises(DBAPIError, match="custom roles exist"):
        command.downgrade(alembic_config, "0002")

    assert "Support" in run_sql(migrated_database, "SELECT name FROM roles")
