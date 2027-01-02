"""What app_user can reach outside row-level security (needs `make up`)."""

import pytest
from sqlalchemy.exc import ProgrammingError

from tests.tenancy.helpers import ORG_A, run_as_app, run_sql

# These skip row-level security, so adding one must be a deliberate choice. See ADR 0003.
PRIVILEGED_FUNCTIONS = {
    "sign_up",
    "request_signup",
    "find_signup_password",
    "confirm_signup",
    "find_join_password",
    "confirm_join_email",
    "find_login",
    "list_user_organizations",
    "find_refresh_token_org",
    "find_invite_email",
    "accept_invite",
    "find_join_link",
    "approve_join_request",
    "reject_join_request",
    "find_google_user",
    "link_google_account",
    "accept_google_invite",
}
IN_PUBLIC_SCHEMA = "pronamespace = 'public'::regnamespace AND prosecdef"


def test_only_known_functions_skip_row_level_security(migrated_database: str) -> None:
    names = run_sql(migrated_database, f"SELECT proname FROM pg_proc WHERE {IN_PUBLIC_SCHEMA}")  # noqa: S608

    assert set(names) == PRIVILEGED_FUNCTIONS


def test_privileged_functions_are_locked_down(migrated_database: str) -> None:
    """Each has a fixed search_path, and not every database user can call it."""
    unsafe = run_sql(
        migrated_database,
        f"SELECT proname FROM pg_proc WHERE {IN_PUBLIC_SCHEMA} AND ("  # noqa: S608
        "NOT 'search_path=pg_catalog, public, pg_temp' = ANY(COALESCE(proconfig, '{}')) "
        # An empty list means the default, which lets everyone call it. Grantee 0 is everyone.
        "OR proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(proacl) WHERE grantee = 0))",
    )

    assert unsafe == []


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM user_credentials",
        "INSERT INTO user_credentials (user_id, password_hash) VALUES (gen_random_uuid(), 'x')",
        "UPDATE user_credentials SET password_hash = 'x'",
        "DELETE FROM user_credentials",
        "SELECT * FROM google_accounts",
        "INSERT INTO google_accounts (subject, user_id) VALUES ('x', gen_random_uuid())",
        "UPDATE google_accounts SET subject = 'x'",
        "DELETE FROM google_accounts",
        "SELECT password_hash FROM join_requests",
        "SELECT email_token_hash FROM join_requests",
        "UPDATE join_requests SET email_verified_at = now()",
        "INSERT INTO join_requests (email_verified_at) VALUES (now())",
        "SELECT * FROM signup_requests",
        "DELETE FROM signup_requests",
        "SELECT * FROM sign_up('s', 'O', 'a@x.test', 'A', 'x')",  # would skip the email
        "UPDATE join_requests SET password_hash = 'x'",
        "UPDATE join_requests SET status = 'approved'",
    ],
)
def test_app_user_cannot_touch_what_people_log_in_with(app_url: str, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(app_url, ORG_A, statement)
