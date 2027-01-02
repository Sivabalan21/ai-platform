"""What an organization may spend per calendar month (UTC), and what it has spent."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement, func

from app.gateway.models import LlmCall

WARN_AT = Decimal("0.8")

BudgetStatus = Literal["ok", "warning", "blocked"]


class NoBudgetError(Exception):
    """The budget is 0, as for every organization that just signed up."""


class BudgetExceededError(Exception):
    def __init__(self, resets_at: datetime) -> None:
        super().__init__("the monthly budget is used up")
        self.resets_at = resets_at


@dataclass(frozen=True)
class Budget:
    limit_usd: Decimal
    spent_usd: Decimal

    @property
    def status(self) -> BudgetStatus:
        if self.spent_usd >= self.limit_usd:
            return "blocked"
        return "warning" if self.spent_usd >= self.limit_usd * WARN_AT else "ok"


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month_start(now: datetime) -> datetime:
    start = month_start(now)
    if start.month == 12:
        return start.replace(year=start.year + 1, month=1)
    return start.replace(month=start.month + 1)


def spent() -> ColumnElement[Decimal]:
    """Sum of the real costs, and of our estimates where the real cost is unknown."""
    return func.coalesce(
        func.sum(func.coalesce(LlmCall.cost_usd, LlmCall.estimated_cost_usd)), Decimal(0)
    )
