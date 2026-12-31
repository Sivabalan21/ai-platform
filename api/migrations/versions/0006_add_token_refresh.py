"""Let the API refresh a login and end it."""

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None

FUNCTION = "find_refresh_token_org(text)"


def upgrade() -> None:
    # A refresh token does not say which tenant it belongs to. This skips row-level security to
    # answer only that. Knowing the hash means having had the token itself.
    op.execute("""
        CREATE FUNCTION find_refresh_token_org(p_token_hash text) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$ SELECT org_id FROM refresh_tokens WHERE token_hash = p_token_hash $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO app_user")

    # Only these two columns can change: a login cannot be extended or given to someone else.
    op.execute("GRANT SELECT, UPDATE (revoked_at) ON refresh_token_families TO app_user")
    op.execute("GRANT SELECT, UPDATE (used_at) ON refresh_tokens TO app_user")


def downgrade() -> None:
    op.execute("REVOKE SELECT, UPDATE (used_at) ON refresh_tokens FROM app_user")
    op.execute("REVOKE SELECT, UPDATE (revoked_at) ON refresh_token_families FROM app_user")
    op.execute(f"DROP FUNCTION {FUNCTION}")
