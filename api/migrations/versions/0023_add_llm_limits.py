"""Let single organizations have their own LLM limits."""

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Empty means the default of the server. No grant: app_user can read these, but only somebody
    # with the admin login can change them.
    op.execute("""
        ALTER TABLE organizations
        ADD COLUMN llm_requests_per_minute integer,
        ADD COLUMN llm_tokens_per_minute integer,
        ADD CONSTRAINT ck_organizations_positive_llm_limits
            CHECK (llm_requests_per_minute > 0 AND llm_tokens_per_minute > 0)
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE organizations
        DROP COLUMN llm_requests_per_minute,
        DROP COLUMN llm_tokens_per_minute
    """)
