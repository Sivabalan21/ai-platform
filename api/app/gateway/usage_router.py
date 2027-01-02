"""Shows an organization what its LLM calls cost this month."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, PlainSerializer
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthDep
from app.auth.permissions import require_permission
from app.core.dependencies import SettingsDep
from app.gateway.budget import Budget, BudgetStatus, month_start, next_month_start, spent
from app.gateway.models import LlmCall
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Organization

router = APIRouter(prefix="/usage", tags=["usage"])

# A string without an exponent. A JSON number would become a float in the browser.
Usd = Annotated[Decimal, PlainSerializer(lambda value: format(value, "f"), return_type=str)]


class UsageLine(BaseModel):
    name: str
    calls: int
    tokens: int
    cost_usd: Usd


class DayLine(BaseModel):
    day: date
    calls: int
    cost_usd: Usd


class UsageResponse(BaseModel):
    month_start: datetime
    resets_at: datetime
    status: BudgetStatus
    budget_usd: Usd
    spent_usd: Usd
    estimated_usd: Usd  # the part of spent_usd that is our estimate
    calls: int
    by_model: list[UsageLine]
    by_feature: list[UsageLine]
    by_day: list[DayLine]  # days without calls are left out


def get_now() -> datetime:
    return datetime.now(UTC)


async def split_by(
    session: AsyncSession, column: ColumnElement[str], this_month: list[ColumnElement[bool]]
) -> list[UsageLine]:
    tokens = func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0)
    rows = await session.execute(
        select(column, func.count(), tokens, spent())
        .where(*this_month)
        .group_by(column)
        .order_by(spent().desc(), column)
    )
    return [
        UsageLine(name=name, calls=calls, tokens=used, cost_usd=cost)
        for name, calls, used, cost in rows
    ]


@router.get("", dependencies=[require_permission("usage:read")])
async def read_usage(
    auth: AuthDep,
    session: TenantSession,
    settings: SettingsDep,
    now: Annotated[datetime, Depends(get_now)],
) -> UsageResponse:
    """Costs of the current calendar month in UTC, and how much of the budget is left."""
    # Row-level security limits this too. We still name the organization, as everywhere.
    this_month = [LlmCall.org_id == auth.org_id, LlmCall.created_at >= month_start(now)]
    calls, total, estimated = (
        await session.execute(
            select(
                func.count(),
                spent(),
                func.coalesce(func.sum(LlmCall.estimated_cost_usd), Decimal(0)),
            ).where(*this_month)
        )
    ).one()
    own_limit = await session.scalar(
        select(Organization.monthly_budget_usd).where(Organization.id == auth.org_id)
    )
    budget = Budget(settings.monthly_budget_usd if own_limit is None else own_limit, total)
    day = func.date(func.timezone("UTC", LlmCall.created_at))
    days = await session.execute(
        select(day, func.count(), spent()).where(*this_month).group_by(day).order_by(day)
    )
    return UsageResponse(
        month_start=month_start(now),
        resets_at=next_month_start(now),
        status=budget.status,
        budget_usd=budget.limit_usd,
        spent_usd=budget.spent_usd,
        estimated_usd=estimated,
        calls=calls,
        by_model=await split_by(session, LlmCall.model.expression, this_month),
        by_feature=await split_by(session, LlmCall.feature.expression, this_month),
        by_day=[DayLine(day=on, calls=count, cost_usd=cost) for on, count, cost in days],
    )
