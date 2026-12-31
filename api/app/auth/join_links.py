"""Switches an organization's join link on and off."""

import secrets
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import JoinLink


async def get_join_link(session: AsyncSession) -> JoinLink | None:
    """Row-level security leaves only our own link."""
    link: JoinLink | None = await session.scalar(select(JoinLink))
    return link


async def reset_join_link(session: AsyncSession, org_id: UUID) -> JoinLink:
    """Switch the link on, or replace it. Every copy of an earlier link stops working."""
    token = secrets.token_urlsafe(32)
    link = await session.scalar(
        insert(JoinLink)
        .values(org_id=org_id, token=token)
        .on_conflict_do_update(
            index_elements=["org_id"], set_={"token": token, "created_at": func.now()}
        )
        .returning(JoinLink)
        .execution_options(populate_existing=True)
    )
    assert link is not None  # noqa: S101  (the statement always returns its row)
    return link


async def remove_join_link(session: AsyncSession) -> None:
    """Requests that people have already sent stay open."""
    await session.execute(delete(JoinLink))
