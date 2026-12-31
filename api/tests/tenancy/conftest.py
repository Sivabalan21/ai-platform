import pytest

from tests.tenancy.helpers import ALLOW_NO_ADMIN, run_sql


@pytest.fixture
def membership_writes(migrated_database: str) -> None:
    """Let app_user write memberships, to test the policies without help from missing grants."""
    run_sql(
        migrated_database,
        "GRANT INSERT, UPDATE, DELETE ON memberships TO app_user",
        ALLOW_NO_ADMIN,
    )
