"""Let an organization have its own roles next to the five built-in ones."""

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Nothing has filled role_permissions yet, so it is simpler to build it again.
    op.execute("DROP TABLE role_permissions")

    # A name no longer identifies a role, because two companies may both have a "Support" role.
    op.execute("ALTER TABLE memberships DROP CONSTRAINT fk_memberships_role_roles")
    op.execute("ALTER TABLE roles DROP CONSTRAINT pk_roles")
    op.execute("""
        ALTER TABLE roles
            ADD COLUMN id uuid NOT NULL DEFAULT gen_random_uuid(),
            ADD COLUMN org_id uuid,
            ADD CONSTRAINT pk_roles PRIMARY KEY (id),
            ADD CONSTRAINT fk_roles_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            -- Built-in roles have no org_id. By default two NULLs count as different, which
            -- would allow a second built-in "admin".
            ADD CONSTRAINT uq_roles_org_id UNIQUE NULLS NOT DISTINCT (org_id, name)
    """)

    op.execute("ALTER TABLE memberships ADD COLUMN role_id uuid")
    op.execute("""
        UPDATE memberships SET role_id = roles.id FROM roles WHERE roles.name = memberships.role
    """)
    op.execute("""
        ALTER TABLE memberships
            DROP COLUMN role,
            ALTER COLUMN role_id SET NOT NULL,
            ADD CONSTRAINT fk_memberships_role_id_roles
                FOREIGN KEY (role_id) REFERENCES roles (id)
    """)
    op.execute("CREATE INDEX ix_memberships_role_id ON memberships (role_id)")

    op.execute("""
        CREATE TABLE role_permissions (
            role_id uuid NOT NULL,
            permission varchar NOT NULL,
            CONSTRAINT pk_role_permissions PRIMARY KEY (role_id, permission),
            CONSTRAINT fk_role_permissions_role_id_roles
                FOREIGN KEY (role_id) REFERENCES roles (id) ON DELETE CASCADE,
            CONSTRAINT fk_role_permissions_permission_permissions
                FOREIGN KEY (permission) REFERENCES permissions (name) ON DELETE CASCADE
        )
    """)

    # A foreign key only checks that the role exists, and it ignores row-level security. Without
    # this trigger a member could be given another organization's role.
    op.execute("""
        CREATE FUNCTION check_membership_role() RETURNS trigger LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM roles
                WHERE id = NEW.role_id AND (org_id IS NULL OR org_id = NEW.org_id)
            ) THEN
                RAISE EXCEPTION 'role does not belong to this organization'
                    USING ERRCODE = 'foreign_key_violation';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER check_membership_role BEFORE INSERT OR UPDATE OF org_id, role_id
        ON memberships FOR EACH ROW EXECUTE FUNCTION check_membership_role()
    """)

    # Reading only. The feature that edits custom roles adds its own grants and write policies.
    for table in ("roles", "role_permissions"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON roles
        FOR SELECT USING (org_id IS NULL OR org_id = current_org_id())
    """)
    op.execute("""
        CREATE POLICY tenant_isolation ON role_permissions
        FOR SELECT USING (EXISTS (
            SELECT 1 FROM roles
            WHERE roles.id = role_permissions.role_id
            AND (roles.org_id IS NULL OR roles.org_id = current_org_id())
        ))
    """)
    op.execute("GRANT SELECT ON role_permissions TO app_user")


def downgrade() -> None:
    # The older tables cannot store custom roles, so stop instead of losing them.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM roles WHERE org_id IS NOT NULL) THEN
                RAISE EXCEPTION 'custom roles exist; delete them before downgrading';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER check_membership_role ON memberships")
    op.execute("DROP FUNCTION check_membership_role()")
    op.execute("DROP TABLE role_permissions")
    op.execute("DROP POLICY tenant_isolation ON roles")
    op.execute("ALTER TABLE roles NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE roles DISABLE ROW LEVEL SECURITY")

    op.execute("ALTER TABLE memberships ADD COLUMN role varchar")
    op.execute("UPDATE memberships SET role = roles.name FROM roles WHERE roles.id = role_id")
    op.execute("ALTER TABLE memberships DROP COLUMN role_id, ALTER COLUMN role SET NOT NULL")
    op.execute("""
        ALTER TABLE roles
            DROP CONSTRAINT uq_roles_org_id,
            DROP CONSTRAINT pk_roles,
            DROP COLUMN id,
            DROP COLUMN org_id,
            ADD CONSTRAINT pk_roles PRIMARY KEY (name)
    """)
    op.execute("""
        ALTER TABLE memberships ADD CONSTRAINT fk_memberships_role_roles
        FOREIGN KEY (role) REFERENCES roles (name)
    """)
    op.execute("""
        CREATE TABLE role_permissions (
            role varchar NOT NULL,
            permission varchar NOT NULL,
            CONSTRAINT pk_role_permissions PRIMARY KEY (role, permission),
            CONSTRAINT fk_role_permissions_role_roles
                FOREIGN KEY (role) REFERENCES roles (name) ON DELETE CASCADE,
            CONSTRAINT fk_role_permissions_permission_permissions
                FOREIGN KEY (permission) REFERENCES permissions (name) ON DELETE CASCADE
        )
    """)
    op.execute("GRANT SELECT ON role_permissions TO app_user")
