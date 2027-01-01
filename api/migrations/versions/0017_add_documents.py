"""Store facts about uploaded documents. The files themselves are in object storage."""

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE documents (
            id uuid NOT NULL,
            org_id uuid NOT NULL,
            project_id uuid NOT NULL,
            name varchar NOT NULL,
            size_bytes bigint NOT NULL,
            sha256 varchar NOT NULL,
            mime_type varchar NOT NULL,
            uploaded_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_documents PRIMARY KEY (id),
            CONSTRAINT fk_documents_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            -- No cascade: deleting the rows would leave the files behind in object storage.
            CONSTRAINT fk_documents_project_id_projects
                FOREIGN KEY (project_id, org_id) REFERENCES projects (id, org_id),
            CONSTRAINT fk_documents_uploaded_by_users
                FOREIGN KEY (uploaded_by) REFERENCES users (id) ON DELETE SET NULL
        )
    """)
    op.execute("CREATE INDEX ix_documents_org_id ON documents (org_id)")
    op.execute("CREATE INDEX ix_documents_project_id ON documents (project_id, org_id)")
    op.execute("CREATE INDEX ix_documents_uploaded_by ON documents (uploaded_by)")

    op.execute("ALTER TABLE documents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE documents FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON documents USING (org_id = current_org_id())")
    op.execute("""
        GRANT SELECT,
            INSERT (id, org_id, project_id, name, size_bytes, sha256, mime_type, uploaded_by)
        ON documents TO app_user
    """)


def downgrade() -> None:
    op.execute("DROP TABLE documents")
