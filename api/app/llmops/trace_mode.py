"""Which trace content mode applies to an organization."""

from typing import cast

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.log import record_event
from app.auth.context import AuthContext
from app.llmops.trace_payload import TraceContentMode
from app.tenancy.models import Organization


async def change_trace_mode(
    session: AsyncSession, auth: AuthContext, mode: TraceContentMode | None
) -> None:
    """None goes back to the default of the server."""
    # The lock makes a second change wait, so that every event names the right old value.
    # With key_share, new rows that point to the organization, such as LLM calls, do not wait.
    query = select(Organization.trace_content_mode).where(Organization.id == auth.org_id)
    old = await session.scalar(query.with_for_update(key_share=True))
    if old == mode:
        return
    await session.execute(
        update(Organization).where(Organization.id == auth.org_id).values(trace_content_mode=mode)
    )
    await record_event(session, auth, "trace_content_mode.changed", {"from": old, "to": mode})


async def chosen_trace_mode(session: AsyncSession, auth: AuthContext) -> TraceContentMode | None:
    """What the organization chose, or None. A constraint in the database allows only our modes."""
    query = select(Organization.trace_content_mode).where(Organization.id == auth.org_id)
    return cast(TraceContentMode | None, await session.scalar(query))
