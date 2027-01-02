"""Add a monthly budget, and an estimate for LLM calls whose cost nobody told us."""

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Empty means the default of the server. Like the other limits, app_user can only read it.
    op.execute("""
        ALTER TABLE organizations
        ADD COLUMN monthly_budget_usd numeric,
        ADD CONSTRAINT ck_organizations_budget_not_negative CHECK (monthly_budget_usd >= 0)
    """)
    # Kept apart from cost_usd, so that a guess never looks like a fact.
    op.execute("""
        ALTER TABLE llm_calls
        ADD COLUMN estimated_cost_usd numeric,
        ADD CONSTRAINT ck_llm_calls_cost_or_estimate
            CHECK (num_nonnulls(cost_usd, estimated_cost_usd) <= 1)
    """)
    op.execute("GRANT INSERT (estimated_cost_usd) ON llm_calls TO app_user")

    op.execute("INSERT INTO permissions (name) VALUES ('usage:read')")
    op.execute("""
        INSERT INTO role_permissions (role_id, permission)
        SELECT id, 'usage:read' FROM roles WHERE org_id IS NULL AND name = 'admin'
    """)


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE name = 'usage:read'")
    op.execute("ALTER TABLE llm_calls DROP COLUMN estimated_cost_usd")
    op.execute("ALTER TABLE organizations DROP COLUMN monthly_budget_usd")
