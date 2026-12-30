"""Checks the grants and policies as app_user, the role the API uses (needs `make up`)."""

from uuid import UUID

import pytest
from sqlalchemy.exc import ProgrammingError

from tests.tenancy.helpers import run_as_app, run_sql

ORG_A = UUID("aaaaaaaa-0000-0000-0000-000000000000")
ORG_B = UUID("bbbbbbbb-0000-0000-0000-000000000000")

# Tables with no tenant data. Any other table must have row-level security.
SHARED_TABLES = {"alembic_version", "roles", "permissions", "role_permissions"}


@pytest.fixture
def two_orgs(migrated_database: str) -> None:
    run_sql(
        migrated_database,
        f"INSERT INTO organizations (id, slug, name) "  # noqa: S608
        f"VALUES ('{ORG_A}', 'a', 'A'), ('{ORG_B}', 'b', 'B')",
        "INSERT INTO users (email, name) VALUES ('asha@x.test', 'Asha')",
        f"INSERT INTO memberships SELECT id, '{ORG_A}', 'admin' FROM users",  # noqa: S608
    )


def test_every_tenant_table_has_forced_row_level_security(migrated_database: str) -> None:
    unprotected = run_sql(
        migrated_database,
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
        "AND relkind IN ('r', 'p') AND NOT (relrowsecurity AND relforcerowsecurity)",
    )

    assert set(unprotected) == SHARED_TABLES


@pytest.mark.usefixtures("two_orgs")
@pytest.mark.parametrize("table", ["organizations", "users", "memberships"])
def test_no_tenant_means_no_rows(app_url: str, table: str) -> None:
    count = f"SELECT count(*) FROM {table}"  # noqa: S608

    assert run_as_app(app_url, None, count) == [0]
    assert run_as_app(app_url, ORG_A, count) == [1]  # the rows do exist


@pytest.mark.usefixtures("two_orgs")
def test_cannot_add_a_member_to_another_org(app_url: str) -> None:
    insert = f"INSERT INTO memberships SELECT id, '{ORG_B}', 'viewer' FROM users"  # noqa: S608

    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(app_url, ORG_A, insert)


@pytest.mark.parametrize("table", ["roles", "permissions"])
def test_shared_tables_are_read_only(app_url: str, table: str) -> None:
    run_as_app(app_url, None, f"SELECT * FROM {table}")  # noqa: S608

    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(app_url, None, f"INSERT INTO {table} VALUES ('owner')")  # noqa: S608
