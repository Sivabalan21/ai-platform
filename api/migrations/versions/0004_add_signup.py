"""Store password hashes and let the API create an organization with its first admin.

Users created before this migration have no password and cannot log in. Only sample data was
affected, and `make seed` gives those users one.
"""

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

SIGN_UP = "sign_up(text, text, text, text, text)"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE user_credentials (
            user_id uuid NOT NULL,
            password_hash varchar NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_user_credentials PRIMARY KEY (user_id),
            CONSTRAINT fk_user_credentials_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
    """)
    # No policy and no grant on purpose: app_user cannot read or write this table directly.
    op.execute("ALTER TABLE user_credentials ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE user_credentials FORCE ROW LEVEL SECURITY")

    # SECURITY DEFINER runs with the rights of the function's owner (the migration login), so it
    # skips row-level security. Keep it to this one job. The fixed search_path stops a caller from
    # substituting their own tables.
    op.execute("""
        CREATE FUNCTION sign_up(
            p_slug text, p_org_name text, p_email text, p_user_name text, p_password_hash text
        ) RETURNS TABLE (new_user_id uuid, new_org_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            INSERT INTO users (email, name) VALUES (p_email, p_user_name)
            ON CONFLICT (email) DO NOTHING
            RETURNING id INTO new_user_id;
            IF new_user_id IS NULL THEN
                RETURN;  -- the email has an account: change nothing and return no row
            END IF;

            INSERT INTO user_credentials (user_id, password_hash)
            VALUES (new_user_id, p_password_hash);

            INSERT INTO organizations (slug, name) VALUES (p_slug, p_org_name)
            RETURNING id INTO new_org_id;

            INSERT INTO memberships (user_id, org_id, role_id)
            SELECT new_user_id, new_org_id, id FROM roles WHERE org_id IS NULL AND name = 'admin';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'the built-in admin role is missing';
            END IF;

            RETURN NEXT;
        END
        $$
    """)
    # Postgres lets everyone call a new function unless told otherwise.
    op.execute(f"REVOKE ALL ON FUNCTION {SIGN_UP} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGN_UP} TO app_user")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {SIGN_UP}")
    op.execute("DROP TABLE user_credentials")
