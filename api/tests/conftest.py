import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.core.dependencies import create_redis
from app.tenancy import seed
from tests.tenancy.helpers import ORG_A, ORG_B, Tenants, run_sql

# Each test process has its own Redis database. The sample organizations have the same ids in every
# test, so processes that share one would use up each other's rate limits.
WORKER = os.environ.get("PYTEST_XDIST_WORKER", "gw0").removeprefix("gw")
REDIS_DATABASE = 1 + int(WORKER) % 15
LOCAL_ADMIN_LOGIN = "postgres:postgres"  # local-only placeholder from .env.example


@pytest.fixture
def settings() -> Settings:
    """Defaults match the local stack and CI; environment variables override them."""
    local_login = "app_user:app_password"  # local-only placeholder from .env.example
    database_url = os.environ.get(
        "DATABASE_URL", f"postgresql+asyncpg://{local_login}@localhost:5433/platform"
    )
    redis_server = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    redis_url = urlsplit(redis_server)._replace(path=f"/{REDIS_DATABASE}").geturl()
    return Settings(
        database_url=SecretStr(database_url),
        redis_url=SecretStr(redis_url),
        secret_key=SecretStr("test-only-key-" * 3),
        s3_endpoint=os.environ.get("S3_ENDPOINT", "http://localhost:9000"),
        s3_access_key=SecretStr(os.environ.get("S3_ACCESS_KEY", "documents_user")),
        s3_secret_key=SecretStr(os.environ.get("S3_SECRET_KEY", "documents_password")),
        s3_bucket=os.environ.get("S3_BUCKET", "documents"),
        # Off even when .env has real keys, so that no test can ever spend money.
        anthropic_api_key=SecretStr(""),
        openai_api_key=SecretStr(""),
        ollama_base_url="",
        google_redirect_url="http://localhost:3001/auth/google/callback",
        public_url="http://localhost:3001",
        email_from="",  # no test may send a real email
        trace_content_mode="metadata",
        # Most tests send many requests from one address. Tests about limits set lower ones.
        llm_requests_per_minute=1_000_000,
        llm_tokens_per_minute=1_000_000_000,
        public_requests_per_minute=1_000_000,
        uploads_per_minute=1_000_000,
        emails_per_address_per_hour=1_000_000,
        emails_per_organization_per_hour=1_000_000,
        langfuse_public_key=SecretStr(""),
        langfuse_secret_key=SecretStr(""),
    )


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    async with create_redis(settings) as redis:
        yield redis


def admin_url() -> str:
    return os.environ.get(
        "DATABASE_ADMIN_URL", f"postgresql+asyncpg://{LOCAL_ADMIN_LOGIN}@localhost:5433/platform"
    )


@contextmanager
def temporary_database(copy_of: str = "template1") -> Iterator[str]:
    """Create a database, yield its admin URL, and drop it at the end."""
    server = admin_url()
    name = f"test_{uuid4().hex}"
    run_sql(server, f"CREATE DATABASE {name} TEMPLATE {copy_of}")
    try:
        yield make_url(server).set(database=name).render_as_string(hide_password=False)
    finally:
        run_sql(server, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config(toml_file=Path(__file__).parents[1] / "pyproject.toml")


@pytest.fixture(scope="session")
def migrated_template(alembic_config: Config) -> Iterator[str]:
    """Name of a migrated database that is only copied. Copying is faster than migrating again.

    No test may connect to it: Postgres cannot copy a database that is in use.
    """
    with temporary_database() as url:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_ADMIN_URL", url)  # migrations/env.py reads this
            command.upgrade(alembic_config, "head")
        yield str(make_url(url).database)


@pytest.fixture(scope="session")
def seeded_template(migrated_template: str) -> Iterator[str]:
    """The same, with the sample data. Loading it takes longer than copying a whole database."""
    with temporary_database(copy_of=migrated_template) as url:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_ADMIN_URL", url)
            patch.setenv("APP_ENV", "local")
            asyncio.run(seed.main())
        yield str(make_url(url).database)


@pytest.fixture
def empty_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A new database, so these tests never touch your development data."""
    with temporary_database() as url:
        monkeypatch.setenv("DATABASE_ADMIN_URL", url)
        yield url


@pytest.fixture
def migrated_database(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """Admin URL of a temporary database with every migration applied.

    It also has the sample data when the test uses the tenants fixture, directly or not.
    """
    has_sample_data = "tenants" in request.fixturenames
    template = request.getfixturevalue(
        "seeded_template" if has_sample_data else "migrated_template"
    )
    with temporary_database(copy_of=template) as url:
        monkeypatch.setenv("DATABASE_ADMIN_URL", url)
        yield url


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
        "INSERT INTO memberships (user_id, org_id, role_id) "  # noqa: S608
        f"SELECT u.id, '{ORG_A}', r.id FROM users u, roles r WHERE r.name = 'admin'",
    )


@pytest.fixture
def tenants(migrated_database: str, app_url: str) -> Tenants:
    """acme-a (8 members) and acme-b (7 members) from the sample data. Dana belongs to both.

    Their ids are the same in every test of one run, but each test has its own database.
    """
    org_a, org_b = run_sql(migrated_database, "SELECT id FROM organizations ORDER BY slug")
    return Tenants(migrated_database, app_url, UUID(str(org_a)), UUID(str(org_b)))
