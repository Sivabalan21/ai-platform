"""Let app_user use the tenancy tables, limited to the current organization's rows."""

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None

# Each rule must be true for a row to be visible. Without FOR SELECT it also applies to writes.
POLICIES = {
    "organizations": "USING (id = current_org_id())",
    "memberships": "USING (org_id = current_org_id())",
    # users has no org_id, so a person is visible when they are a member of the current org.
    "users": """FOR SELECT USING (EXISTS (
        SELECT 1 FROM memberships
        WHERE memberships.user_id = users.id AND memberships.org_id = current_org_id()
    ))""",
}


def upgrade() -> None:
    # The setting is missing or '' when no tenant was set. Both become NULL, and nothing equals
    # NULL, so a request that forgets its tenant sees no rows.
    op.execute("""
        CREATE FUNCTION current_org_id() RETURNS uuid LANGUAGE sql STABLE
        RETURN NULLIF(current_setting('app.current_org', true), '')::uuid
    """)

    for table, rule in POLICIES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Without FORCE, the role that owns the table would skip the policy.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} {rule}")

    # Read-only until a feature needs to write. Take care with memberships: its policy checks the
    # organization but not the person, so adding any user id makes that person visible.
    op.execute(
        "GRANT SELECT ON organizations, users, memberships, roles, permissions, role_permissions "
        "TO app_user"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE ALL ON organizations, users, memberships, roles, permissions, role_permissions "
        "FROM app_user"
    )
    for table in POLICIES:
        op.execute(f"DROP POLICY tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION current_org_id()")
