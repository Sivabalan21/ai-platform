"""The database session for request handlers, limited to the caller's organization."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthDep, not_authenticated
from app.core.dependencies import EngineDep
from app.tenancy.current_org import set_current_org
from app.tenancy.models import Membership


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
        await set_current_org(session, auth.org_id)
        # The token can be up to 15 minutes old, and the person may have been removed since.
        membership = select(Membership.user_id).where(
            Membership.user_id == auth.user_id, Membership.org_id == auth.org_id
        )
        if await session.scalar(membership) is None:
            raise not_authenticated()
        yield session


# "function" commits before the response is sent, so a failed commit cannot be reported as success.
TenantSession = Annotated[AsyncSession, Depends(get_tenant_session, scope="function")]
