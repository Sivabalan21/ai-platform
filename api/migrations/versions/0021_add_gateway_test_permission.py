"""Let admins try a prompt against any model."""

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("INSERT INTO permissions (name) VALUES ('gateway:test')")
    op.execute("""
        INSERT INTO role_permissions (role_id, permission)
        SELECT id, 'gateway:test' FROM roles WHERE org_id IS NULL AND name = 'admin'
    """)


def downgrade() -> None:
    # Also removes it from every role, because role_permissions deletes with the permission.
    op.execute("DELETE FROM permissions WHERE name = 'gateway:test'")
