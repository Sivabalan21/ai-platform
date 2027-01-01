"""Checks the grants and policies as app_user, the role the API uses (needs `make up`)."""

import pytest
from sqlalchemy.exc import ProgrammingError

from tests.tenancy.helpers import ORG_A, ORG_B, run_as_app, run_sql

# Tables with no tenant data. Any other table must have row-level security.
SHARED_TABLES = {"alembic_version", "permissions"}


def test_every_tenant_table_has_forced_row_level_security(migrated_database: str) -> None:
    unprotected = run_sql(
        migrated_database,
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
        "AND CASE WHEN relkind IN ('r', 'p') THEN NOT (relrowsecurity AND relforcerowsecurity) "
        # A view skips the policies unless it runs with the rights of the role that queries it.
        "WHEN relkind = 'v' "
        "THEN NOT 'security_invoker=true' = ANY(COALESCE(reloptions, '{}')) "
        # Materialized views and foreign tables cannot have policies at all.
        "ELSE relkind IN ('m', 'f') END",
    )

    assert set(unprotected) == SHARED_TABLES


@pytest.mark.usefixtures("two_orgs")
@pytest.mark.parametrize("table", ["organizations", "users", "memberships"])
def test_no_tenant_means_no_rows(app_url: str, table: str) -> None:
    count = f"SELECT count(*) FROM {table}"  # noqa: S608

    assert run_as_app(app_url, None, count) == [0]
    assert run_as_app(app_url, ORG_A, count) == [1]  # the rows do exist


@pytest.mark.usefixtures("two_orgs", "membership_writes")
def test_cannot_move_a_member_to_another_org(app_url: str) -> None:
    move = f"UPDATE memberships SET org_id = '{ORG_B}'"  # noqa: S608

    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(app_url, ORG_A, move)


def test_app_user_has_only_the_listed_write_grants(migrated_database: str) -> None:
    """When a feature needs to write, list its grant here, so that every new one is a choice."""
    writable = run_sql(
        migrated_database,
        "SELECT relname || ' ' || privilege FROM pg_class, "
        "unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) AS privilege "
        "WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p', 'v', 'm', 'f') "
        "AND (has_table_privilege('app_user', oid, privilege) OR (privilege IN "
        "('INSERT', 'UPDATE') AND has_any_column_privilege('app_user', oid, privilege)))",
    )

    assert set(writable) == {
        "audit_events INSERT",  # never UPDATE or DELETE: history cannot be rewritten
        "document_readers DELETE",
        "document_readers INSERT",
        "documents INSERT",
        "documents UPDATE",  # access only
        "invites DELETE",
        "invites INSERT",
        "invites UPDATE",  # everything except accepted_at, email and org_id
        "join_links DELETE",
        "join_links INSERT",
        "join_links UPDATE",
        "join_requests DELETE",
        "join_requests INSERT",
        "llm_calls INSERT",  # never UPDATE or DELETE: costs cannot be rewritten
        "memberships DELETE",
        "memberships UPDATE",  # role_id only
        "organizations UPDATE",  # trace_content_mode only
        "project_members DELETE",
        "project_members INSERT",
        "projects DELETE",
        "projects INSERT",
        "projects UPDATE",  # name only
        "refresh_token_families INSERT",
        "refresh_token_families UPDATE",  # revoked_at only
        "refresh_tokens INSERT",
        "refresh_tokens UPDATE",  # used_at only
        "role_permissions DELETE",
        "role_permissions INSERT",
        "roles DELETE",
        "roles INSERT",
        "roles UPDATE",  # name only
    }


@pytest.mark.usefixtures("two_orgs", "membership_writes")
def test_cannot_add_a_member_to_another_org(app_url: str) -> None:
    insert = (
        "INSERT INTO memberships (user_id, org_id, role_id) "  # noqa: S608
        f"SELECT u.id, '{ORG_B}', r.id FROM users u, roles r WHERE r.name = 'viewer'"
    )

    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(app_url, ORG_A, insert)


def test_permission_list_is_read_only(app_url: str) -> None:
    run_as_app(app_url, None, "SELECT * FROM permissions")

    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(app_url, None, "INSERT INTO permissions (name) VALUES ('everything')")
