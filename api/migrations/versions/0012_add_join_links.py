"""Give an organization a link that people can use to ask to join."""

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # The token is stored readable, unlike invite and refresh tokens. It only lets people ask, and
    # admins need to copy it again without breaking the links they have already shared.
    op.execute("""
        CREATE TABLE join_links (
            org_id uuid NOT NULL,
            token varchar NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_join_links PRIMARY KEY (org_id),
            CONSTRAINT uq_join_links_token UNIQUE (token),
            CONSTRAINT fk_join_links_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE join_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE join_links FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON join_links USING (org_id = current_org_id())")
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (token, created_at), DELETE ON join_links TO app_user
    """)


def downgrade() -> None:
    op.execute("DROP TABLE join_links")
