"""The usage ledger."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class LlmCall(Base):
    """One call to a model. It never holds the prompt or the answer.

    Rows are only added. Tokens and cost are empty when the provider did not report them, which
    happens when a call fails or the user leaves early. We may still have paid for those.
    """

    __tablename__ = "llm_calls"
    __table_args__ = (
        CheckConstraint("status IN ('succeeded', 'failed', 'cancelled')", name="known_status"),
        CheckConstraint(
            "status <> 'succeeded' OR num_nulls(input_tokens, cached_input_tokens, "
            "cache_write_input_tokens, output_tokens, cost_usd) = 0",
            name="success_has_a_cost",
        ),
        CheckConstraint("num_nonnulls(cost_usd, estimated_cost_usd) <= 1", name="cost_or_estimate"),
        Index("ix_llm_calls_org_id", "org_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    feature: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    status: Mapped[str]
    error_kind: Mapped[str | None]
    attempts: Mapped[int]
    input_tokens: Mapped[int | None]  # all input, including the two cache parts
    cached_input_tokens: Mapped[int | None]
    cache_write_input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[Decimal | None]
    # The most that the call can have cost. Only when cost_usd is unknown.
    estimated_cost_usd: Mapped[Decimal | None]
    latency_ms: Mapped[int]
    ttft_ms: Mapped[int | None]  # only for streamed answers
    trace_id: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
