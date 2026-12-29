"""Runs the real migrations on an empty temporary database (needs `make up`)."""

import asyncio
import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

LOCAL_ADMIN_LOGIN = "postgres:postgres"  # local-only placeholder from .env.example
TABLES = {
    "organizations",
    "users",
    "memberships",
    "roles",
    "permissions",
    "role_permissions",
}


def run_sql(url: str, *statements: str) -> list[str]:
    """Run each statement as admin and return the first column of the last one."""

    async def run() -> list[str]:
        engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
        async with engine.connect() as connection:
            for statement in statements:
                result = await connection.execute(text(statement))
            return list(result.scalars()) if result.returns_rows else []

    return asyncio.run(run())


def table_names(url: str) -> set[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
    return set(run_sql(url, query)) - {"alembic_version"}


@pytest.fixture
def empty_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A new database, so these tests never touch your development data."""
    admin_url = os.environ.get(
        "DATABASE_ADMIN_URL", f"postgresql+asyncpg://{LOCAL_ADMIN_LOGIN}@localhost:5433/platform"
    )
    name = f"test_{uuid4().hex}"
    run_sql(admin_url, f"CREATE DATABASE {name}")
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_ADMIN_URL", url)  # migrations/env.py reads this
    try:
        yield url
    finally:
        run_sql(admin_url, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def alembic_config() -> Config:
    return Config(toml_file=Path(__file__).parents[2] / "pyproject.toml")


def test_migrations_apply_undo_and_apply_again(empty_database: str, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    assert table_names(empty_database) == TABLES

    command.downgrade(alembic_config, "base")
    assert table_names(empty_database) == set()

    command.upgrade(alembic_config, "head")
    assert table_names(empty_database) == TABLES


def test_migrations_match_the_models(empty_database: str, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.check(alembic_config)  # raises if a model changed without a migration


def test_roles_are_created(empty_database: str, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")

    roles = run_sql(empty_database, "SELECT name FROM roles")

    assert set(roles) == {"admin", "engineer", "pm", "analyst", "viewer"}


def test_many_users_share_a_role_but_each_has_one_role_per_org(
    empty_database: str, alembic_config: Config
) -> None:
    command.upgrade(alembic_config, "head")
    add_membership = (
        "INSERT INTO memberships (user_id, org_id, role) "
        "SELECT u.id, o.id, '{role}' FROM users u, organizations o WHERE {where}"
    )
    run_sql(
        empty_database,
        "INSERT INTO organizations (slug, name) VALUES ('a', 'A'), ('b', 'B')",
        "INSERT INTO users (email, name) VALUES ('asha@x.test', 'Asha'), ('ben@x.test', 'Ben')",
        add_membership.format(role="engineer", where="o.slug = 'a'"),
        add_membership.format(role="viewer", where="o.slug = 'b' AND u.name = 'Asha'"),
    )
    assert run_sql(empty_database, "SELECT count(*) FROM memberships") == [3]

    second_role = add_membership.format(role="admin", where="o.slug = 'a' AND u.name = 'Asha'")
    with pytest.raises(IntegrityError, match="pk_memberships"):
        run_sql(empty_database, second_role)


def test_email_must_be_lowercase(empty_database: str, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")

    with pytest.raises(IntegrityError, match="ck_users_email_lowercase"):
        run_sql(empty_database, "INSERT INTO users (email, name) VALUES ('Asha@x.test', 'Asha')")
