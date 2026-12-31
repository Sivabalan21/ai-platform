"""Login records of one organization are out of reach for another (needs `make up`)."""

import pytest
from sqlalchemy.exc import ProgrammingError

from tests.tenancy.helpers import ORG_A, ORG_B, run_as_app, run_sql

TABLES = ("refresh_token_families", "refresh_tokens")
FAMILY = "cccccccc-0000-0000-0000-000000000000"


@pytest.fixture
def login_in_org_a(migrated_database: str, two_orgs: None) -> None:
    run_sql(
        migrated_database,
        "INSERT INTO refresh_token_families (id, org_id, user_id, expires_at) "  # noqa: S608
        f"SELECT '{FAMILY}', '{ORG_A}', id, now() + interval '1 day' FROM users",
        "INSERT INTO refresh_tokens (token_hash, org_id, family_id) "  # noqa: S608
        f"VALUES ('hash', '{ORG_A}', '{FAMILY}')",
    )


@pytest.mark.usefixtures("login_in_org_a")
@pytest.mark.parametrize("table", TABLES)
def test_policy_hides_other_orgs_even_with_full_grants(
    migrated_database: str, app_url: str, table: str
) -> None:
    run_sql(migrated_database, f"GRANT SELECT, UPDATE, DELETE ON {table} TO app_user")
    count = f"SELECT count(*) FROM {table}"  # noqa: S608

    assert run_as_app(app_url, ORG_A, count) == [1]
    assert run_as_app(app_url, ORG_B, count) == [0]
    assert run_as_app(app_url, None, count) == [0]
    assert run_as_app(app_url, ORG_B, f"DELETE FROM {table} RETURNING org_id") == []  # noqa: S608


@pytest.mark.usefixtures("login_in_org_a")
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO refresh_token_families (id, org_id, user_id, expires_at) "  # noqa: S608
        f"VALUES (gen_random_uuid(), '{ORG_A}', gen_random_uuid(), now())",
        "INSERT INTO refresh_tokens (token_hash, org_id, family_id) "  # noqa: S608
        f"VALUES ('other', '{ORG_A}', '{FAMILY}')",
    ],
)
def test_cannot_add_a_login_to_another_org(app_url: str, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(app_url, ORG_B, statement)


@pytest.mark.usefixtures("login_in_org_a")
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE refresh_token_families SET expires_at = now() + interval '10 years'",
        "UPDATE refresh_token_families SET user_id = gen_random_uuid()",
        "UPDATE refresh_tokens SET token_hash = 'chosen by an attacker'",
    ],
)
def test_app_user_cannot_extend_or_reassign_a_login(app_url: str, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(app_url, ORG_A, statement)
