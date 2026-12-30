import asyncio
import os
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.tenancy import seed
from tests.tenancy.helpers import ORG_A, ORG_B, Tenants, run_sql

LOCAL_ADMIN_LOGIN = "postgres:postgres"  # local-only placeholder from .env.example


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


@pytest.fixture
def migrated_database(empty_database: str, alembic_config: Config) -> str:
    """Admin URL of a temporary database with every migration applied."""
    command.upgrade(alembic_config, "head")
    return empty_database


@pytest.fixture
def app_url(migrated_database: str, settings: Settings) -> str:
    """The same temporary database, but logged in as app_user like the API."""
    name = make_url(migrated_database).database
    url = make_url(settings.database_url.get_secret_value()).set(database=name)
    return url.render_as_string(hide_password=False)


@pytest.fixture
def two_orgs(migrated_database: str) -> None:
    run_sql(
        migrated_database,
        f"INSERT INTO organizations (id, slug, name) "  # noqa: S608
        f"VALUES ('{ORG_A}', 'a', 'A'), ('{ORG_B}', 'b', 'B')",
        "INSERT INTO users (email, name) VALUES ('asha@x.test', 'Asha')",
        f"INSERT INTO memberships SELECT id, '{ORG_A}', 'admin' FROM users",  # noqa: S608
    )


@pytest.fixture
def tenants(migrated_database: str, app_url: str, monkeypatch: pytest.MonkeyPatch) -> Tenants:
    """acme-a (8 members) and acme-b (7 members) from the sample data. Dana belongs to both."""
    monkeypatch.setenv("APP_ENV", "local")
    asyncio.run(seed.main())
    org_a, org_b = run_sql(migrated_database, "SELECT id FROM organizations ORDER BY slug")
    return Tenants(migrated_database, app_url, UUID(str(org_a)), UUID(str(org_b)))


@pytest.fixture
def membership_writes(migrated_database: str) -> None:
    """Let app_user write memberships, to test the policies without help from missing grants."""
    run_sql(migrated_database, "GRANT INSERT, UPDATE, DELETE ON memberships TO app_user")
