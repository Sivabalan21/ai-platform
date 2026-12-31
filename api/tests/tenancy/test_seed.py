"""Runs the seed script on a temporary database (needs `make up`)."""

import asyncio

import pytest

from app.core.config import AdminSettings
from app.tenancy import seed
from tests.tenancy.helpers import run_sql

MEMBERS_OF = (
    "SELECT u.name || ' ' || r.name FROM memberships m JOIN users u ON u.id = m.user_id "
    "JOIN roles r ON r.id = m.role_id "
    "JOIN organizations o ON o.id = m.org_id WHERE o.slug = '{slug}'"
)
ROLES = {"admin", "engineer", "pm", "analyst", "viewer"}


# migrated_database points DATABASE_ADMIN_URL at the temporary database, and main() reads that.
def test_seeding_twice_creates_each_row_once(
    migrated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "local")

    asyncio.run(seed.main())
    asyncio.run(seed.main())

    acme_a = run_sql(migrated_database, MEMBERS_OF.format(slug="acme-a"))
    acme_b = run_sql(migrated_database, MEMBERS_OF.format(slug="acme-b"))
    assert (len(acme_a), len(acme_b)) == (8, 7)
    assert {member.split()[1] for member in acme_a} == ROLES
    assert {member.split()[1] for member in acme_b} == ROLES
    assert "Dana engineer" in acme_a
    assert "Dana viewer" in acme_b
    assert run_sql(migrated_database, "SELECT count(*) FROM users") == [14]


def test_refuses_to_run_outside_local_development(
    migrated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(SystemExit, match="only for local"):
        asyncio.run(seed.main())

    assert run_sql(migrated_database, "SELECT count(*) FROM organizations") == [0]


def test_refuses_to_run_when_the_environment_is_not_stated(
    migrated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setitem(AdminSettings.model_config, "env_file", None)

    with pytest.raises(SystemExit, match="only for local"):
        asyncio.run(seed.main())

    assert run_sql(migrated_database, "SELECT count(*) FROM organizations") == [0]
