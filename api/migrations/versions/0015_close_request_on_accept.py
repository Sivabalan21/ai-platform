"""Accepting an invite also closes the person's open request to join."""

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | None = None
depends_on: str | None = None

# Otherwise the request and its password hash would stay, and it could let the person back in after
# they are removed. The invite is locked first, in the same order as when the API approves.
CLOSE_REQUEST = """
            DELETE FROM join_requests
            WHERE org_id = invite.org_id AND email = invite.email AND status = 'pending';
"""


def replace_accept_invite(extra_step: str) -> None:
    """Everything except the extra step is the same as in 0009. Replacing keeps the grants."""
    op.execute(f"""
        CREATE OR REPLACE FUNCTION accept_invite(
            p_token_hash text, p_user_id uuid, p_user_name text, p_password_hash text
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            invite invites;
            member_id uuid;
            inviter_permissions text[];
        BEGIN
            -- The lock makes a second attempt with the same link wait, and then find it used.
            SELECT * INTO invite FROM invites
            WHERE token_hash = p_token_hash AND accepted_at IS NULL AND expires_at > now()
            FOR UPDATE;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;
            SELECT coalesce(array_agg(p.permission::text), '{{}}') INTO inviter_permissions
            FROM memberships m JOIN role_permissions p ON p.role_id = m.role_id
            WHERE m.user_id = invite.invited_by AND m.org_id = invite.org_id;
            IF NOT 'members:invite' = ANY (inviter_permissions) OR EXISTS (
                SELECT 1 FROM role_permissions
                WHERE role_id = invite.role_id AND permission <> ALL (inviter_permissions)
            ) THEN
                RETURN NULL;
            END IF;
            IF p_user_id IS NULL THEN
                INSERT INTO users (email, name) VALUES (invite.email, p_user_name)
                ON CONFLICT (email) DO NOTHING
                RETURNING id INTO member_id;
                IF member_id IS NOT NULL THEN
                    INSERT INTO user_credentials (user_id, password_hash)
                    VALUES (member_id, p_password_hash);
                END IF;
            ELSE
                -- An account can only accept an invite sent to its own email.
                SELECT id INTO member_id FROM users WHERE id = p_user_id AND email = invite.email;
            END IF;
            IF member_id IS NULL THEN
                RETURN NULL;
            END IF;

            INSERT INTO memberships (user_id, org_id, role_id)
            VALUES (member_id, invite.org_id, invite.role_id)
            ON CONFLICT (user_id, org_id) DO NOTHING;
            UPDATE invites SET accepted_at = now() WHERE id = invite.id;
            {extra_step}
            RETURN invite.org_id;
        END
        $$
    """)  # noqa: S608  (extra_step is a constant from this file)


def upgrade() -> None:
    replace_accept_invite(CLOSE_REQUEST)


def downgrade() -> None:
    replace_accept_invite("")
