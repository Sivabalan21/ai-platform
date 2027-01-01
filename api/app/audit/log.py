"""Adds events to the audit log."""

from typing import Literal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditEvent
from app.auth.context import AuthContext

Action = Literal["trace_content_mode.changed"]


async def record_event(
    session: AsyncSession, auth: AuthContext, action: Action, details: dict[str, str | None]
) -> None:
    """Use the transaction of the change itself, so that neither can exist without the other."""
    await session.execute(
        insert(AuditEvent).values(
            org_id=auth.org_id, user_id=auth.user_id, action=action, details=details
        )
    )
