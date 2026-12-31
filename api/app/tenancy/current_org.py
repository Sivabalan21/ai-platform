"""Tells Postgres which organization the current transaction belongs to."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession


async def set_current_org(transaction: AsyncConnection | AsyncSession, org_id: UUID) -> None:
    """Same as SET LOCAL, which cannot take a bound parameter.

    The final `true` makes the value end with the transaction, so the next request on this
    connection cannot inherit it.
    """
    await transaction.execute(
        text("SELECT set_config('app.current_org', :org_id, true)"), {"org_id": str(org_id)}
    )
