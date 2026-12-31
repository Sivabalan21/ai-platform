import asyncio
from uuid import UUID

import pytest

from app.tenancy import seed
from tests.tenancy.helpers import ORG_A, ORG_B, Tenants, run_sql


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
