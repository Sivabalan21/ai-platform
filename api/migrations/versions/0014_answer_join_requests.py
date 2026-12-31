"""Approve and reject requests to join."""

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | None = None
depends_on: str | None = None

FUNCTIONS = ("approve_join_request(uuid, uuid, uuid)", "reject_join_request(uuid, uuid)")


def upgrade() -> None:
    # Approving creates an account and a membership, which app_user may not do itself. The API
    # checks first that the role is not stronger than the approver's. Only 'approved' changes
    # anything. The other results leave the request open.
    op.execute("""
        CREATE FUNCTION approve_join_request(
            p_request_id uuid, p_role_id uuid, p_decided_by uuid
        ) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            request join_requests;
            member_id uuid;
        BEGIN
            -- The lock makes a second admin wait, and then find the request answered.
            SELECT * INTO request FROM join_requests
            WHERE id = p_request_id AND org_id = current_org_id()
                AND status = 'pending' AND expires_at > now()
            FOR UPDATE;
            IF NOT FOUND THEN
                RETURN 'not_open';
            END IF;
            -- Only a backup: the API locks the invite before it calls this, in the same order as
            -- accept_invite(). Otherwise the two could wait for each other forever.
            PERFORM 1 FROM invites
            WHERE org_id = request.org_id AND email = request.email AND accepted_at IS NULL
            FOR UPDATE;

            IF request.user_id IS NULL THEN
                INSERT INTO users (email, name) VALUES (request.email, request.name)
                ON CONFLICT (email) DO NOTHING
                RETURNING id INTO member_id;
                -- Whoever asked never proved that this account is theirs.
                IF member_id IS NULL THEN
                    RETURN 'email_taken';
                END IF;
                INSERT INTO user_credentials (user_id, password_hash)
                VALUES (member_id, request.password_hash);
            ELSE
                SELECT id INTO member_id FROM users
                WHERE id = request.user_id AND email = request.email;
                IF member_id IS NULL THEN
                    RETURN 'email_taken';
                END IF;
            END IF;

            INSERT INTO memberships (user_id, org_id, role_id)
            VALUES (member_id, request.org_id, p_role_id)
            ON CONFLICT (user_id, org_id) DO NOTHING;
            IF NOT FOUND THEN
                RETURN 'already_member';
            END IF;
            -- An invite that stays open would let them back in after being removed.
            DELETE FROM invites
            WHERE org_id = request.org_id AND email = request.email AND accepted_at IS NULL;
            UPDATE join_requests
            SET status = 'approved', password_hash = NULL,
                decided_at = now(), decided_by = p_decided_by
            WHERE id = request.id;
            RETURN 'approved';
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION reject_join_request(p_request_id uuid, p_decided_by uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            UPDATE join_requests
            SET status = 'rejected', password_hash = NULL,
                decided_at = now(), decided_by = p_decided_by
            WHERE id = p_request_id AND org_id = current_org_id()
                AND status = 'pending' AND expires_at > now();
            RETURN FOUND;
        END
        $$
    """)
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO app_user")


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
