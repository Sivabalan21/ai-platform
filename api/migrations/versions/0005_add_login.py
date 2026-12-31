"""Let the API check a login, and store refresh tokens."""

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None

FUNCTIONS = ("find_login(text)", "list_user_organizations(uuid)")
TABLES = ("refresh_token_families", "refresh_tokens")


def upgrade() -> None:
    # Both functions skip row-level security, because login starts before the tenant is known.
    op.execute("""
        CREATE FUNCTION find_login(p_email text)
        RETURNS TABLE (user_id uuid, password_hash text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT u.id, c.password_hash
            FROM users u JOIN user_credentials c ON c.user_id = u.id
            WHERE u.email = p_email
        $$
    """)
    # Call this only after the password was checked: it tells where a person works.
    op.execute("""
        CREATE FUNCTION list_user_organizations(p_user_id uuid)
        RETURNS TABLE (org_id uuid, name text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT o.id, o.name
            FROM memberships m JOIN organizations o ON o.id = m.org_id
            WHERE m.user_id = p_user_id
            ORDER BY o.name, o.id
        $$
    """)
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO app_user")

    # One family per login. Revoking it ends that login, whichever of its tokens is presented.
    op.execute("""
        CREATE TABLE refresh_token_families (
            id uuid NOT NULL,
            org_id uuid NOT NULL,
            user_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            CONSTRAINT pk_refresh_token_families PRIMARY KEY (id),
            -- Lets refresh_tokens point to (id, org_id), so both rows are in the same tenant.
            CONSTRAINT uq_refresh_token_families_id UNIQUE (id, org_id),
            -- Only members can log in, and removing a member deletes their logins.
            CONSTRAINT fk_refresh_token_families_user_id_memberships
                FOREIGN KEY (user_id, org_id) REFERENCES memberships (user_id, org_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE INDEX ix_refresh_token_families_user_id ON refresh_token_families (user_id, org_id)
    """)
    op.execute("""
        CREATE TABLE refresh_tokens (
            token_hash varchar NOT NULL,
            org_id uuid NOT NULL,
            family_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            used_at timestamptz,
            CONSTRAINT pk_refresh_tokens PRIMARY KEY (token_hash),
            CONSTRAINT fk_refresh_tokens_family_id_refresh_token_families
                FOREIGN KEY (family_id, org_id) REFERENCES refresh_token_families (id, org_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens (family_id, org_id)")

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (org_id = current_org_id())")
        # Login only adds rows. Refreshing a token will need more, and will add it.
        op.execute(f"GRANT INSERT ON {table} TO app_user")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
