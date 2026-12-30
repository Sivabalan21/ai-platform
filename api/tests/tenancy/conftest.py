import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url

from app.core.config import Settings
from tests.tenancy.helpers import run_sql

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
