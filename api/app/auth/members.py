"""Changing and removing members. Every such change goes through a function here, so that a step
such as approval by a second person can be added in one place."""

from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.auth.models import Invite, JoinRequest
from app.auth.roles import (
    UnknownRoleError,
    find_role_to_give,
    permissions_of_member,
    refuse_stronger,
)
from app.core.database import CHECK_VIOLATION, FOREIGN_KEY_VIOLATION, error_code
from app.tenancy.models import Membership, User


class MemberNotFoundError(Exception):
    """No such person in this organization."""


class LastAdminError(Exception):
    """The organization would have no admin left."""


async def lock_weaker_member(session: AsyncSession, auth: AuthContext, user_id: UUID) -> None:
    """Make sure the member exists and cannot do more than the caller.

    The lock keeps their role from changing between this check and what follows.
    """
    member = await session.scalar(
        select(Membership.user_id).where(Membership.user_id == user_id).with_for_update()
    )
    if member is None:
        raise MemberNotFoundError
    await refuse_stronger(session, auth.user_id, await permissions_of_member(session, user_id))


async def change_member_role(
    session: AsyncSession, auth: AuthContext, user_id: UUID, role_name: str
) -> None:
    """Give a member another role. It applies to their next request."""
    await lock_weaker_member(session, auth, user_id)
    role_id = await find_role_to_give(session, auth.user_id, role_name)
    try:
        await session.execute(
            update(Membership).where(Membership.user_id == user_id).values(role_id=role_id)
        )
    except IntegrityError as error:
        if error_code(error) == CHECK_VIOLATION:  # from the keep_an_admin trigger
            raise LastAdminError from None
        if error_code(error) == FOREIGN_KEY_VIOLATION:  # the role was deleted a moment ago
            raise UnknownRoleError from None
        raise


async def remove_member(session: AsyncSession, auth: AuthContext, user_id: UUID) -> None:
    """Take a person out of this organization. Their account and other organizations stay.

    The database also deletes their logins here and the invites they sent.
    """
    await lock_weaker_member(session, auth, user_id)
    # Otherwise an open invite, or approving an old request, would let them back in.
    email = select(User.email).where(User.id == user_id).scalar_subquery()
    await session.execute(delete(Invite).where(Invite.email == email, Invite.accepted_at.is_(None)))
    await session.execute(
        delete(JoinRequest).where(JoinRequest.email == email, JoinRequest.status == "pending")
    )
    try:
        await session.execute(delete(Membership).where(Membership.user_id == user_id))
    except IntegrityError as error:
        if error_code(error) == CHECK_VIOLATION:  # from the keep_an_admin trigger
            raise LastAdminError from None
        raise
