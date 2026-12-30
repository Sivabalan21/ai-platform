"""The database session for request handlers, limited to the caller's organization."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthDep
from app.core.dependencies import EngineDep


async def get_tenant_session(engine: EngineDep, auth: AuthDep) -> AsyncIterator[AsyncSession]:
    """Run the handler in one transaction.

    It rolls back only when the handler raises. Returning an error response still commits.
    The session ends with the handler, so streamed responses and background tasks cannot use it.
    """
    # close_resets_only=False makes later use an error. By default the session would reopen without
    # a tenant and quietly find no rows.
    async with (
        AsyncSession(engine, expire_on_commit=False, close_resets_only=False) as session,
        session.begin(),
    ):
        # Same as SET LOCAL, which cannot take a bound parameter. The final `true` makes the value
        # end with the transaction, so the next request on this connection cannot inherit it.
        await session.execute(
            text("SELECT set_config('app.current_org', :org_id, true)"),
            {"org_id": str(auth.org_id)},
        )
        yield session


# "function" commits before the response is sent, so a failed commit cannot be reported as success.
TenantSession = Annotated[AsyncSession, Depends(get_tenant_session, scope="function")]
