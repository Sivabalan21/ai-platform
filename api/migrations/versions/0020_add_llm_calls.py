"""Record every LLM call, with its tokens and cost."""

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE llm_calls (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            org_id uuid NOT NULL,
            user_id uuid,
            feature varchar NOT NULL,
            provider varchar NOT NULL,
            model varchar NOT NULL,
            status varchar NOT NULL,
            error_kind varchar,
            attempts integer NOT NULL,
            -- Empty means unknown, which is not the same as zero.
            input_tokens integer,
            cached_input_tokens integer,
            cache_write_input_tokens integer,
            output_tokens integer,
            cost_usd numeric,
            latency_ms integer NOT NULL,
            ttft_ms integer,
            trace_id varchar,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_llm_calls PRIMARY KEY (id),
            CONSTRAINT fk_llm_calls_org_id_organizations
                FOREIGN KEY (org_id) REFERENCES organizations (id) ON DELETE CASCADE,
            -- The cost stays when the person is deleted.
            CONSTRAINT fk_llm_calls_user_id_users
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE SET NULL,
            CONSTRAINT ck_llm_calls_known_status
                CHECK (status IN ('succeeded', 'failed', 'cancelled')),
            CONSTRAINT ck_llm_calls_success_has_a_cost CHECK (
                status <> 'succeeded'
                OR num_nulls(input_tokens, cached_input_tokens, cache_write_input_tokens,
                             output_tokens, cost_usd) = 0
            )
        )
    """)
    # For "what did this organization spend this month".
    op.execute("CREATE INDEX ix_llm_calls_org_id ON llm_calls (org_id, created_at)")
    op.execute("CREATE INDEX ix_llm_calls_user_id ON llm_calls (user_id)")

    op.execute("ALTER TABLE llm_calls ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE llm_calls FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON llm_calls USING (org_id = current_org_id())")
    # No UPDATE or DELETE: the API can add to the ledger, but never rewrite it. created_at is left
    # out, so that the API cannot choose the date of a cost either.
    op.execute("""
        GRANT SELECT, INSERT (
            org_id, user_id, feature, provider, model, status, error_kind, attempts,
            input_tokens, cached_input_tokens, cache_write_input_tokens, output_tokens, cost_usd,
            latency_ms, ttft_ms, trace_id
        ) ON llm_calls TO app_user
    """)


def downgrade() -> None:
    op.execute("DROP TABLE llm_calls")
