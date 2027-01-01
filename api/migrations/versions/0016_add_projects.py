"""Group work into projects, each with its own members."""

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE projects (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL,
            name varchar NOT NULL,
            created_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_projects PRIMARY KEY (id),
            -- Lets other tables point to a project and its organization together.
            CONSTRAINT uq_projects_id UNIQUE (id, org_id),
            CONSTRAINT fk_projects_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            CONSTRAINT fk_projects_created_by_users
                FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL
        )
    """)
    op.execute("CREATE UNIQUE INDEX ix_projects_org_id ON projects (org_id, lower(name))")
    op.execute("CREATE INDEX ix_projects_created_by ON projects (created_by)")

    # Both foreign keys include org_id, so the project and the person must belong to the same
    # organization. Removing somebody from the organization also removes them from its projects.
    op.execute("""
        CREATE TABLE project_members (
            project_id uuid NOT NULL,
            user_id uuid NOT NULL,
            org_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_project_members PRIMARY KEY (project_id, user_id),
            CONSTRAINT fk_project_members_project_id_projects
                FOREIGN KEY (project_id, org_id) REFERENCES projects (id, org_id)
                ON DELETE CASCADE,
            CONSTRAINT fk_project_members_user_id_memberships
                FOREIGN KEY (user_id, org_id) REFERENCES memberships (user_id, org_id)
                ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_project_members_user_id ON project_members (user_id, org_id)")

    for table in ("projects", "project_members"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (org_id = current_org_id())")
    op.execute("""
        GRANT SELECT, INSERT (org_id, name, created_by), UPDATE (name), DELETE
        ON projects TO app_user
    """)
    op.execute("""
        GRANT SELECT, INSERT (project_id, user_id, org_id), DELETE ON project_members TO app_user
    """)


def downgrade() -> None:
    op.execute("DROP TABLE project_members")
    op.execute("DROP TABLE projects")
