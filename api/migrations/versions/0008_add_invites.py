"""Invite people to an organization by email."""

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None

FUNCTIONS = ("find_invite_email(text)", "accept_invite(text, uuid, text, text)")


def upgrade() -> None:
    op.execute("""
        CREATE TABLE invites (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL,
            email varchar NOT NULL,
            role_id uuid NOT NULL,
            token_hash varchar NOT NULL,
            invited_by uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            accepted_at timestamptz,
            CONSTRAINT pk_invites PRIMARY KEY (id),
            CONSTRAINT uq_invites_token_hash UNIQUE (token_hash),
            CONSTRAINT ck_invites_email_lowercase CHECK (email = lower(email)),
            CONSTRAINT fk_invites_role_id_roles FOREIGN KEY (role_id) REFERENCES roles (id),
            -- Removing a member also cancels the invites they sent.
            CONSTRAINT fk_invites_invited_by_memberships
                FOREIGN KEY (invited_by, org_id) REFERENCES memberships (user_id, org_id)
                ON DELETE CASCADE
        )
    """)
    # One open invite per person, so inviting again replaces the old link.
    op.execute("""
        CREATE UNIQUE INDEX ix_invites_org_id ON invites (org_id, email) WHERE accepted_at IS NULL
    """)
    op.execute("CREATE INDEX ix_invites_invited_by ON invites (invited_by, org_id)")
    op.execute("CREATE INDEX ix_invites_role_id ON invites (role_id)")
    # The same rule as for members: the role is built in or belongs to this organization.
    op.execute("""
        CREATE TRIGGER check_invite_role BEFORE INSERT OR UPDATE OF org_id, role_id
        ON invites FOR EACH ROW EXECUTE FUNCTION check_membership_role()
    """)

    op.execute("ALTER TABLE invites ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invites FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON invites USING (org_id = current_org_id())")
    # accepted_at is missing on purpose: only accept_invite() may set it.
    op.execute("""
        GRANT SELECT, INSERT (org_id, email, role_id, token_hash, invited_by, expires_at),
            UPDATE (role_id, token_hash, invited_by, created_at, expires_at)
        ON invites TO app_user
    """)

    # The person accepting has no tenant yet, so these two skip row-level security. Both need the
    # secret from the invite.
    op.execute("""
        CREATE FUNCTION find_invite_email(p_token_hash text) RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT email FROM invites
            WHERE token_hash = p_token_hash AND accepted_at IS NULL AND expires_at > now()
        $$
    """)
    # p_user_id is the existing account whose password the API has checked. Without one, a new
    # account is created from the name and password hash. Returns NULL and changes nothing when
    # the invite cannot be used.
    op.execute("""
        CREATE FUNCTION accept_invite(
            p_token_hash text, p_user_id uuid, p_user_name text, p_password_hash text
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            invite invites;
            member_id uuid;
        BEGIN
            -- The lock makes a second attempt with the same link wait, and then find it used.
            SELECT * INTO invite FROM invites
            WHERE token_hash = p_token_hash AND accepted_at IS NULL AND expires_at > now()
            FOR UPDATE;
            IF NOT FOUND THEN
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
            RETURN invite.org_id;
        END
        $$
    """)
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO app_user")


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
    op.execute("DROP TABLE invites")
