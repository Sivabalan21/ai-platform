"""Runs the real migrations on an empty temporary database (needs `make up`)."""

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from tests.tenancy.helpers import run_sql

TABLES = {
    "organizations",
    "users",
    "memberships",
    "roles",
    "permissions",
    "role_permissions",
    "user_credentials",
    "refresh_token_families",
    "refresh_tokens",
    "invites",
    "join_links",
    "join_requests",
    "signup_requests",
    "projects",
    "project_members",
    "documents",
    "document_readers",
    "google_accounts",
    "llm_calls",
    "audit_events",
}


def table_names(url: str) -> set[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
    return set(run_sql(url, query)) - {"alembic_version"}


def test_migrations_apply_undo_and_apply_again(empty_database: str, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    assert table_names(empty_database) == TABLES

    command.downgrade(alembic_config, "base")
    assert table_names(empty_database) == set()

    command.upgrade(alembic_config, "head")
    assert table_names(empty_database) == TABLES


def test_migrations_match_the_models(migrated_database: str, alembic_config: Config) -> None:
    command.check(alembic_config)  # raises if a model changed without a migration


def test_roles_are_created(migrated_database: str) -> None:
    roles = run_sql(migrated_database, "SELECT name FROM roles")

    assert set(roles) == {"admin", "engineer", "pm", "analyst", "viewer"}


def test_many_users_share_a_role_but_each_has_one_role_per_org(
    migrated_database: str,
) -> None:
    add_membership = (
        "INSERT INTO memberships (user_id, org_id, role_id) "
        "SELECT u.id, o.id, r.id FROM users u, organizations o, roles r "
        "WHERE r.name = '{role}' AND {where}"
    )
    run_sql(
        migrated_database,
        "INSERT INTO organizations (slug, name) VALUES ('a', 'A'), ('b', 'B')",
        "INSERT INTO users (email, name) VALUES ('asha@x.test', 'Asha'), ('ben@x.test', 'Ben')",
        add_membership.format(role="engineer", where="o.slug = 'a'"),
        add_membership.format(role="viewer", where="o.slug = 'b' AND u.name = 'Asha'"),
    )
    assert run_sql(migrated_database, "SELECT count(*) FROM memberships") == [3]

    second_role = add_membership.format(role="admin", where="o.slug = 'a' AND u.name = 'Asha'")
    with pytest.raises(IntegrityError, match="pk_memberships"):
        run_sql(migrated_database, second_role)


def test_email_must_be_lowercase(migrated_database: str) -> None:
    with pytest.raises(IntegrityError, match="ck_users_email_lowercase"):
        run_sql(migrated_database, "INSERT INTO users (email, name) VALUES ('Asha@x.test', 'Asha')")
