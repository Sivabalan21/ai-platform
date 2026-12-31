"""Add the permissions and give them to the built-in roles."""

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None

# A copy of app/auth/permissions.yaml as it was here. A migration must keep doing the same thing
# forever, so it cannot read a file that will change.
EVERYONE = ("admin", "engineer", "pm", "analyst", "viewer")
ROLES_BY_PERMISSION = {
    "members:read": ("admin", "engineer", "pm", "analyst"),
    "members:invite": ("admin",),
    "members:manage": ("admin",),
    "roles:manage": ("admin",),
    "projects:read": EVERYONE,
    "projects:write": ("admin", "engineer", "pm"),
    "documents:read": EVERYONE,
    "documents:write": ("admin", "engineer", "pm", "analyst"),
}


def upgrade() -> None:
    connection = op.get_bind()
    for permission, roles in ROLES_BY_PERMISSION.items():
        connection.execute(
            sa.text("INSERT INTO permissions (name) VALUES (:permission)"),
            {"permission": permission},
        )
        connection.execute(
            sa.text(
                "INSERT INTO role_permissions (role_id, permission) "
                "SELECT id, :permission FROM roles WHERE org_id IS NULL AND name = ANY(:roles)"
            ),
            {"permission": permission, "roles": list(roles)},
        )


def downgrade() -> None:
    # Also removes them from every role, because role_permissions deletes with the permission.
    op.get_bind().execute(
        sa.text("DELETE FROM permissions WHERE name = ANY(:names)"),
        {"names": list(ROLES_BY_PERMISSION)},
    )
