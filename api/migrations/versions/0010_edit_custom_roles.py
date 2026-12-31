"""Let an organization create, edit and delete its own roles."""

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # "Support" and "support" would look like the same role, so names now ignore case.
    op.execute("ALTER TABLE roles DROP CONSTRAINT uq_roles_org_id")
    op.execute("""
        CREATE UNIQUE INDEX ix_roles_org_id ON roles (org_id, lower(name)) NULLS NOT DISTINCT
    """)
    # A weak custom role called "Admin" would mislead whoever hands out roles.
    op.execute("""
        ALTER TABLE roles ADD CONSTRAINT ck_roles_name_not_built_in CHECK (
            org_id IS NULL
            OR lower(name) NOT IN ('admin', 'engineer', 'pm', 'analyst', 'viewer')
        )
    """)

    # These add to the read policies from 0003. Built-in roles have no org_id, so they never match
    # and stay read-only.
    op.execute("CREATE POLICY edit_own ON roles USING (org_id = current_org_id())")
    op.execute("""
        CREATE POLICY edit_own ON role_permissions USING (EXISTS (
            SELECT 1 FROM roles
            WHERE roles.id = role_permissions.role_id AND roles.org_id = current_org_id()
        ))
    """)
    op.execute("GRANT INSERT (org_id, name), UPDATE (name), DELETE ON roles TO app_user")
    op.execute("GRANT INSERT, DELETE ON role_permissions TO app_user")

    # An accepted invite is history and must not keep its role alive. Deleting the role empties
    # role_id there, while the check still refuses to delete a role that an open invite needs.
    op.execute("""
        ALTER TABLE invites
            ALTER COLUMN role_id DROP NOT NULL,
            ADD CONSTRAINT ck_invites_open_has_role
                CHECK (role_id IS NOT NULL OR accepted_at IS NOT NULL),
            DROP CONSTRAINT fk_invites_role_id_roles,
            ADD CONSTRAINT fk_invites_role_id_roles
                FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE SET NULL
    """)
    op.execute("DROP TRIGGER check_invite_role ON invites")
    op.execute("""
        CREATE TRIGGER check_invite_role BEFORE INSERT OR UPDATE OF org_id, role_id
        ON invites FOR EACH ROW WHEN (NEW.role_id IS NOT NULL)
        EXECUTE FUNCTION check_membership_role()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER check_invite_role ON invites")
    op.execute("""
        CREATE TRIGGER check_invite_role BEFORE INSERT OR UPDATE OF org_id, role_id
        ON invites FOR EACH ROW EXECUTE FUNCTION check_membership_role()
    """)
    # The older table needs a role, so accepted invites of deleted roles cannot be kept.
    op.execute("DELETE FROM invites WHERE role_id IS NULL")
    op.execute("""
        ALTER TABLE invites
            DROP CONSTRAINT fk_invites_role_id_roles,
            ADD CONSTRAINT fk_invites_role_id_roles FOREIGN KEY (role_id) REFERENCES roles (id),
            DROP CONSTRAINT ck_invites_open_has_role,
            ALTER COLUMN role_id SET NOT NULL
    """)
    op.execute("REVOKE INSERT, DELETE ON role_permissions FROM app_user")
    op.execute("REVOKE INSERT (org_id, name), UPDATE (name), DELETE ON roles FROM app_user")
    op.execute("DROP POLICY edit_own ON role_permissions")
    op.execute("DROP POLICY edit_own ON roles")
    op.execute("ALTER TABLE roles DROP CONSTRAINT ck_roles_name_not_built_in")
    op.execute("DROP INDEX ix_roles_org_id")
    op.execute("""
        ALTER TABLE roles ADD CONSTRAINT uq_roles_org_id UNIQUE NULLS NOT DISTINCT (org_id, name)
    """)
