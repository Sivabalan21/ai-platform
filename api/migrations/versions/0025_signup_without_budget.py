"""Give organizations that sign up no budget for paid models."""

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | None = None
depends_on: str | None = None

# The same function as in 0004, except for how it creates the organization.
SIGN_UP = """
        CREATE OR REPLACE FUNCTION sign_up(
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

            CREATE_ORGANIZATION
            RETURNING id INTO new_org_id;

            INSERT INTO memberships (user_id, org_id, role_id)
            SELECT new_user_id, new_org_id, id FROM roles WHERE org_id IS NULL AND name = 'admin';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'the built-in admin role is missing';
            END IF;

            RETURN NEXT;
        END
        $$
"""


def upgrade() -> None:
    # Anybody can sign up, as often as they like. With the default budget, each new organization
    # would be more money to spend. Somebody with the admin login raises it. Free models work.
    op.execute(
        SIGN_UP.replace(
            "CREATE_ORGANIZATION",
            "INSERT INTO organizations (slug, name, monthly_budget_usd) "
            "VALUES (p_slug, p_org_name, 0)",
        )
    )


def downgrade() -> None:
    op.execute(
        SIGN_UP.replace(
            "CREATE_ORGANIZATION",
            "INSERT INTO organizations (slug, name) VALUES (p_slug, p_org_name)",
        )
    )
