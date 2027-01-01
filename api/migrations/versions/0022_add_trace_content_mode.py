"""Let an organization choose what traces contain, and record who changed it."""

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Empty means that the organization did not choose, so the default of the server applies.
    op.execute("""
        ALTER TABLE organizations
        ADD COLUMN trace_content_mode varchar,
        ADD CONSTRAINT ck_organizations_known_trace_content_mode
            CHECK (trace_content_mode IN ('full', 'metadata'))
    """)
    # Only this column. Row-level security already limits it to the caller's own organization.
    op.execute("GRANT UPDATE (trace_content_mode) ON organizations TO app_user")

    op.execute("""
        CREATE TABLE audit_events (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL,
            user_id uuid,
            action varchar NOT NULL,
            details jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_audit_events PRIMARY KEY (id),
            CONSTRAINT fk_audit_events_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            CONSTRAINT fk_audit_events_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL
        )
    """)
    op.execute("CREATE INDEX ix_audit_events_org_id ON audit_events (org_id, created_at)")
    op.execute("CREATE INDEX ix_audit_events_user_id ON audit_events (user_id)")
    op.execute("ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit_events FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON audit_events USING (org_id = current_org_id())")
    # Events can only be added, and the API cannot choose their date.
    op.execute("""
        GRANT SELECT, INSERT (org_id, user_id, action, details) ON audit_events TO app_user
    """)

    op.execute("INSERT INTO permissions (name) VALUES ('settings:manage')")
    op.execute("""
        INSERT INTO role_permissions (role_id, permission)
        SELECT id, 'settings:manage' FROM roles WHERE org_id IS NULL AND name = 'admin'
    """)


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE name = 'settings:manage'")
    op.execute("DROP TABLE audit_events")
    # Also removes the grant and the constraint of the column.
    op.execute("ALTER TABLE organizations DROP COLUMN trace_content_mode")
