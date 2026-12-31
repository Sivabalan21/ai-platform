"""Let the API change and remove members, and never let an organization lose its last admin."""

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # The policy from 0002 already limits both to the current organization. There is still no
    # INSERT, so only sign_up() and accept_invite() can add a member.
    op.execute("GRANT UPDATE (role_id), DELETE ON memberships TO app_user")
    op.execute("GRANT DELETE ON invites TO app_user")

    op.execute("""
        CREATE FUNCTION keep_an_admin() RETURNS trigger LANGUAGE plpgsql
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            admin_role uuid;
        BEGIN
            SELECT id INTO admin_role FROM roles WHERE org_id IS NULL AND name = 'admin';
            IF OLD.role_id = admin_role AND (TG_OP = 'DELETE' OR NEW.role_id <> admin_role) THEN
                -- Two admins who demote each other would each still see the other as an admin. The
                -- lock makes the second one wait, and then see the result of the first.
                PERFORM pg_advisory_xact_lock(hashtextextended('admins of ' || OLD.org_id, 0));
                IF NOT EXISTS (
                    SELECT 1 FROM memberships
                    WHERE org_id = OLD.org_id AND role_id = admin_role AND user_id <> OLD.user_id
                -- When the whole organization is deleted, its row is already gone here.
                ) AND EXISTS (SELECT 1 FROM organizations WHERE id = OLD.org_id) THEN
                    RAISE EXCEPTION 'an organization needs at least one admin'
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER keep_an_admin BEFORE DELETE OR UPDATE OF role_id
        ON memberships FOR EACH ROW EXECUTE FUNCTION keep_an_admin()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER keep_an_admin ON memberships")
    op.execute("DROP FUNCTION keep_an_admin()")
    op.execute("REVOKE DELETE ON invites FROM app_user")
    op.execute("REVOKE UPDATE (role_id), DELETE ON memberships FROM app_user")
