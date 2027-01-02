"""Create accounts only after the person has shown that the email address is theirs."""

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | None = None
depends_on: str | None = None

SIGN_UP = "sign_up(text, text, text, text, text)"
FUNCTIONS = (
    "request_signup(text, text, text, text, text, text, timestamptz)",
    "find_signup_password(text)",
    "confirm_signup(text)",
    "find_join_password(text)",
    "confirm_join_email(text)",
)

# The same function as in 0014, except for CHECK_EMAIL.
APPROVE = """
        CREATE OR REPLACE FUNCTION approve_join_request(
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
            CHECK_EMAIL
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
"""
CHECK_EMAIL = """-- Somebody with an account has shown its password, so only new people need this.
            IF request.user_id IS NULL AND request.email_verified_at IS NULL THEN
                RETURN 'not_verified';
            END IF;"""


def upgrade() -> None:
    # --- Signup: what somebody typed waits here. It has no tenant, because none exists yet. ---
    op.execute("""
        CREATE TABLE signup_requests (
            token_hash varchar NOT NULL,
            email varchar NOT NULL,
            slug varchar NOT NULL,
            org_name varchar NOT NULL,
            user_name varchar NOT NULL,
            password_hash varchar NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            CONSTRAINT pk_signup_requests PRIMARY KEY (token_hash),
            CONSTRAINT ck_signup_requests_email_lowercase CHECK (email = lower(email))
        )
    """)
    op.execute("CREATE INDEX ix_signup_requests_email ON signup_requests (email)")
    # No policy and no grant on purpose: app_user reaches this only through the functions below.
    op.execute("ALTER TABLE signup_requests ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE signup_requests FORCE ROW LEVEL SECURITY")

    # Several open requests for one email are fine: each has its own link and password.
    op.execute("""
        CREATE FUNCTION request_signup(
            p_token_hash text, p_email text, p_slug text, p_org_name text,
            p_user_name text, p_password_hash text, p_expires_at timestamptz
        ) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended('signup ' || p_email, 0));
            DELETE FROM signup_requests WHERE email = p_email AND expires_at <= now();
            -- Of other people: skip rows in use, or two requests could wait for each other.
            DELETE FROM signup_requests WHERE token_hash IN (
                SELECT token_hash FROM signup_requests WHERE expires_at <= now()
                FOR UPDATE SKIP LOCKED
            );
            IF EXISTS (SELECT 1 FROM users WHERE email = p_email) THEN
                RETURN 'email_taken';
            END IF;
            INSERT INTO signup_requests
                (token_hash, email, slug, org_name, user_name, password_hash, expires_at)
            VALUES (p_token_hash, p_email, p_slug, p_org_name, p_user_name, p_password_hash,
                p_expires_at);
            RETURN 'stored';
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION find_signup_password(p_token_hash text) RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT password_hash FROM signup_requests
            WHERE token_hash = p_token_hash AND expires_at > now()
        $$
    """)
    # No row: the link is not valid. A row with empty ids: the email got an account meanwhile.
    op.execute("""
        CREATE FUNCTION confirm_signup(p_token_hash text)
        RETURNS TABLE (new_user_id uuid, new_org_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
        DECLARE
            request signup_requests;
        BEGIN
            -- Two links for one email take turns, or they could wait for each other forever.
            PERFORM pg_advisory_xact_lock(hashtextextended('signup ' || r.email, 0))
            FROM signup_requests r WHERE r.token_hash = p_token_hash;
            SELECT * INTO request FROM signup_requests r
            WHERE r.token_hash = p_token_hash AND r.expires_at > now();
            IF NOT FOUND THEN
                RETURN;
            END IF;
            SELECT s.new_user_id, s.new_org_id INTO new_user_id, new_org_id
            FROM sign_up(request.slug, request.org_name, request.email, request.user_name,
                request.password_hash) s;
            DELETE FROM signup_requests r WHERE r.email = request.email;
            RETURN NEXT;
        END
        $$
    """)
    # Only confirm_signup() may create an organization now.
    op.execute(f"REVOKE EXECUTE ON FUNCTION {SIGN_UP} FROM app_user")

    # --- Requests to join ---
    op.execute("""
        ALTER TABLE join_requests
            ADD COLUMN email_token_hash varchar,
            ADD COLUMN email_verified_at timestamptz,
            ADD CONSTRAINT uq_join_requests_email_token_hash UNIQUE (email_token_hash)
    """)
    # The API cannot set email_verified_at itself. It needs the secret from the email.
    op.execute("""
        GRANT SELECT (email_verified_at), INSERT (email_token_hash) ON join_requests TO app_user
    """)
    op.execute("""
        CREATE FUNCTION find_join_password(p_token_hash text) RETURNS text
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            SELECT password_hash FROM join_requests
            WHERE email_token_hash = p_token_hash AND status = 'pending' AND expires_at > now()
        $$
    """)
    # Returns the name of the organization, or nothing when the link is not valid.
    op.execute("""
        CREATE FUNCTION confirm_join_email(p_token_hash text) RETURNS text
        LANGUAGE sql SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $$
            UPDATE join_requests j SET email_verified_at = now(), email_token_hash = NULL
            FROM organizations o
            WHERE j.email_token_hash = p_token_hash AND j.status = 'pending'
                AND j.expires_at > now() AND o.id = j.org_id
            RETURNING o.name
        $$
    """)
    op.execute(APPROVE.replace("CHECK_EMAIL", CHECK_EMAIL))

    for function in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO app_user")


def downgrade() -> None:
    op.execute(APPROVE.replace("CHECK_EMAIL", ""))
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
    op.execute("""
        ALTER TABLE join_requests DROP COLUMN email_token_hash, DROP COLUMN email_verified_at
    """)
    op.execute("DROP TABLE signup_requests")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGN_UP} TO app_user")
