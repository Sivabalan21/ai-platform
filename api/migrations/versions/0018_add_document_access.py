"""Let the uploader of a document choose who can read it."""

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE documents
            ADD COLUMN access varchar NOT NULL DEFAULT 'project',
            ADD CONSTRAINT ck_documents_known_access
                CHECK (access IN ('organization', 'project', 'people')),
            -- Lets other tables point to a document and its organization together.
            ADD CONSTRAINT uq_documents_id UNIQUE (id, org_id)
    """)
    op.execute("GRANT UPDATE (access) ON documents TO app_user")

    # Used only when access is 'people'. Both foreign keys include org_id, so nobody from another
    # organization can be listed. Removing somebody from the organization deletes their rows.
    op.execute("""
        CREATE TABLE document_readers (
            document_id uuid NOT NULL,
            user_id uuid NOT NULL,
            org_id uuid NOT NULL,
            CONSTRAINT pk_document_readers PRIMARY KEY (document_id, user_id),
            CONSTRAINT fk_document_readers_document_id_documents
                FOREIGN KEY (document_id, org_id) REFERENCES documents (id, org_id)
                ON DELETE CASCADE,
            CONSTRAINT fk_document_readers_user_id_memberships
                FOREIGN KEY (user_id, org_id) REFERENCES memberships (user_id, org_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_document_readers_user_id ON document_readers (user_id, org_id)")
    op.execute("ALTER TABLE document_readers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_readers FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON document_readers USING (org_id = current_org_id())"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON document_readers TO app_user")


def downgrade() -> None:
    op.execute("DROP TABLE document_readers")
    op.execute("REVOKE UPDATE (access) ON documents FROM app_user")
    op.execute("""
        ALTER TABLE documents
            DROP CONSTRAINT uq_documents_id,
            DROP CONSTRAINT ck_documents_known_access,
            DROP COLUMN access
    """)
