"""Let people ask to join an organization through its link."""

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Nothing is created in users or memberships yet. A new person's name and password hash wait
    # here, and somebody who has an account already is linked by user_id.
    op.execute("""
        CREATE TABLE join_requests (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL,
            email varchar NOT NULL,
            name varchar NOT NULL,
            user_id uuid,
            password_hash varchar,
            status varchar NOT NULL DEFAULT 'pending',
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            decided_at timestamptz,
            decided_by uuid,
            CONSTRAINT pk_join_requests PRIMARY KEY (id),
            CONSTRAINT ck_join_requests_email_lowercase CHECK (email = lower(email)),
            CONSTRAINT ck_join_requests_known_status
                CHECK (status IN ('pending', 'approved', 'rejected')),
            CONSTRAINT ck_join_requests_one_proof
                CHECK (status <> 'pending' OR (user_id IS NULL) <> (password_hash IS NULL)),
            CONSTRAINT ck_join_requests_no_hash_after_decision
                CHECK (status = 'pending' OR password_hash IS NULL),
            CONSTRAINT fk_join_requests_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            CONSTRAINT fk_join_requests_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT fk_join_requests_decided_by_users
                FOREIGN KEY (decided_by) REFERENCES users (id) ON DELETE SET NULL
        )
    """)
    # One open request per person and organization.
    op.execute("""
        CREATE UNIQUE INDEX ix_join_requests_org_id ON join_requests (org_id, email)
        WHERE status = 'pending'
    """)
    op.execute("CREATE INDEX ix_join_requests_user_id ON join_requests (user_id)")
    op.execute("CREATE INDEX ix_join_requests_decided_by ON join_requests (decided_by)")

    op.execute("ALTER TABLE join_requests ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE join_requests FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON join_requests USING (org_id = current_org_id())")
    # The API can store a password hash but never read it back, and it cannot answer a request.
    op.execute("""
        GRANT SELECT (id, org_id, email, name, user_id, status, created_at, expires_at,
                decided_at, decided_by),
            INSERT (org_id, email, name, user_id, password_hash, expires_at),
            DELETE
        ON join_requests TO app_user
    """)

    # The person asking has no tenant yet, so this skips row-level security. It needs the link.
    op.execute("""
        CREATE FUNCTION find_join_link(p_token text) RETURNS TABLE (org_id uuid, name text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT o.id, o.name FROM join_links l JOIN organizations o ON o.id = l.org_id
            WHERE l.token = p_token
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION find_join_link(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION find_join_link(text) TO app_user")


def downgrade() -> None:
    op.execute("DROP FUNCTION find_join_link(text)")
    op.execute("DROP TABLE join_requests")
