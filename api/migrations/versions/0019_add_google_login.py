"""Let people log in with Google."""

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | None = None
depends_on: str | None = None

FUNCTIONS = (
    "find_google_user(text)",
    "link_google_account(text, uuid, text)",
    "accept_google_invite(text, text, text, text)",
)


def upgrade() -> None:
    op.execute("""
        CREATE TABLE google_accounts (
            subject varchar NOT NULL,
            user_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_google_accounts PRIMARY KEY (subject),
            CONSTRAINT uq_google_accounts_user_id UNIQUE (user_id),
            CONSTRAINT fk_google_accounts_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        )
    """)
    # No policy and no grant on purpose, as for user_credentials: whoever can write a row here can
    # log in as that person. Only the functions below use the table.
    op.execute("ALTER TABLE google_accounts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE google_accounts FORCE ROW LEVEL SECURITY")

    # Login starts before the tenant is known, so these skip row-level security. See ADR 0003.
    op.execute("""
        CREATE FUNCTION find_google_user(p_subject text) RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$ SELECT user_id FROM google_accounts WHERE subject = p_subject $$
    """)
    # Call this only after the password of the account was checked. Returns false when the emails
    # differ, or when one of the two is already linked to something else.
    op.execute("""
        CREATE FUNCTION link_google_account(p_subject text, p_user_id uuid, p_email text)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            INSERT INTO google_accounts (subject, user_id)
            SELECT p_subject, id FROM users WHERE id = p_user_id AND email = p_email
            ON CONFLICT DO NOTHING;
            RETURN EXISTS (
                SELECT 1 FROM google_accounts WHERE subject = p_subject AND user_id = p_user_id
            );
        END
        $$
    """)
    # Creates an account without a password when this Google account is new. accept_invite() checks
    # the invite, and that it was sent to this person's email. Returns NULL and changes nothing
    # when the invite cannot be used, or when the email has an account that is not linked.
    op.execute("""
        CREATE FUNCTION accept_google_invite(
            p_token_hash text, p_subject text, p_email text, p_name text
        ) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            member_id uuid;
            joined_org uuid;
        BEGIN
            -- Lock the invite before creating a user, in the same order as accept_invite() and
            -- approve_join_request(). Otherwise two of them could wait for each other.
            PERFORM 1 FROM invites
            WHERE token_hash = p_token_hash AND accepted_at IS NULL FOR UPDATE;

            SELECT user_id INTO member_id FROM google_accounts WHERE subject = p_subject;
            IF member_id IS NULL THEN
                INSERT INTO users (email, name) VALUES (p_email, p_name)
                ON CONFLICT (email) DO NOTHING
                RETURNING id INTO member_id;
                IF member_id IS NULL THEN
                    RETURN NULL;
                END IF;
                INSERT INTO google_accounts (subject, user_id) VALUES (p_subject, member_id);
            END IF;

            joined_org := accept_invite(p_token_hash, member_id, NULL, NULL);
            IF joined_org IS NULL THEN
                RAISE EXCEPTION 'the invite cannot be used' USING ERRCODE = 'no_data_found';
            END IF;
            RETURN joined_org;
        EXCEPTION
            -- Catching an error also undoes the new account.
            WHEN no_data_found OR unique_violation THEN RETURN NULL;
        END
        $$
    """)
    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO app_user")


def downgrade() -> None:
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
    op.execute("DROP TABLE google_accounts")
