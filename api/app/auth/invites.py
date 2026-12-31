"""Inviting people to an organization, and accepting an invite."""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import ColumnElement, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.context import AuthContext
from app.auth.fields import MIN_PASSWORD_LENGTH
from app.auth.login import FIND_LOGIN
from app.auth.models import Invite
from app.auth.passwords import hash_password, verify_password
from app.auth.roles import (
    UnknownRoleError,
    find_role_to_give,
    permissions_of_role,
    refuse_stronger,
)
from app.auth.tokens import hash_token
from app.core.database import FOREIGN_KEY_VIOLATION, error_code, violated_constraint
from app.tenancy.models import Role, User

INVITE_LIFETIME = timedelta(days=7)

FIND_INVITE_EMAIL = text("SELECT find_invite_email(:token_hash)")
ACCEPT_INVITE = text("SELECT accept_invite(:token_hash, :user_id, :user_name, :password_hash)")


class AlreadyMemberError(Exception):
    """The email already belongs to a member of this organization."""


class InviteNotFoundError(Exception):
    """No open invite with this id in this organization."""


class InviterRemovedError(Exception):
    """The person inviting was removed from the organization a moment ago."""


class InvalidInviteError(Exception):
    """Unknown, used, replaced or expired. Callers must not say which."""


class WrongPasswordError(Exception):
    """The email already has an account, and this is not its password."""


class NewAccountDetailsError(Exception):
    """A new account needs a name and a long enough password."""


@dataclass(frozen=True)
class NewInvite:
    id: UUID
    expires_at: datetime
    token: str


@dataclass(frozen=True)
class OpenInvite:
    id: UUID
    email: str
    role: str
    invited_by: str
    created_at: datetime
    expires_at: datetime


async def list_open_invites(session: AsyncSession, *, limit: int, offset: int) -> list[OpenInvite]:
    """Invites that nobody has accepted, newest first. Expired ones stay in the list."""
    rows = await session.execute(
        select(
            Invite.id,
            Invite.email,
            Role.name.label("role"),
            User.name.label("invited_by"),
            Invite.created_at,
            Invite.expires_at,
        )
        .join(Role, Role.id == Invite.role_id)
        .join(User, User.id == Invite.invited_by)
        .where(Invite.accepted_at.is_(None))
        .order_by(Invite.created_at.desc(), Invite.id)
        .limit(limit)
        .offset(offset)
    )
    return [OpenInvite(**row._mapping) for row in rows]


async def lock_weaker_invite(
    session: AsyncSession, auth: AuthContext, condition: ColumnElement[bool]
) -> UUID | None:
    """Return the open invite, or None. Its role must not be able to do more than the caller.

    The lock settles a race with the person accepting it: only one of the two can win.
    """
    result = await session.execute(
        select(Invite.id, Invite.role_id)
        .where(condition, Invite.accepted_at.is_(None))
        .with_for_update()
    )
    invite = result.one_or_none()
    if invite is None:
        return None
    await refuse_stronger(session, auth.user_id, await permissions_of_role(session, invite.role_id))
    return UUID(str(invite.id))


async def cancel_invite(session: AsyncSession, auth: AuthContext, invite_id: UUID) -> None:
    """Make the link of an open invite useless."""
    if await lock_weaker_invite(session, auth, Invite.id == invite_id) is None:
        raise InviteNotFoundError
    await session.execute(delete(Invite).where(Invite.id == invite_id))


async def refuse_member(session: AsyncSession, email: str) -> None:
    """Row-level security shows only our own members, so this never reveals that somebody has an
    account in another organization."""
    if await session.scalar(select(User.id).where(User.email == email)) is not None:
        raise AlreadyMemberError


async def create_invite(
    session: AsyncSession, auth: AuthContext, *, email: str, role_name: str
) -> NewInvite:
    """Store an invite and return its secret. An open invite for the same email is replaced."""
    role_id = await find_role_to_give(session, auth.user_id, role_name)
    # Two people inviting the same email take turns. Otherwise neither would see the other's
    # invite, and a weaker one could replace a stronger one.
    await session.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"invite {auth.org_id} {email}", 0))
        )
    )
    await refuse_member(session, email)
    # Replacing an invite cancels it, so the same rule applies as for cancelling.
    await lock_weaker_invite(session, auth, Invite.email == email)

    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + INVITE_LIFETIME
    new = {
        "role_id": role_id,
        "token_hash": hash_token(token),
        "invited_by": auth.user_id,
        "expires_at": expires_at,
    }
    try:
        invite_id = await session.scalar(
            insert(Invite)
            .values(org_id=auth.org_id, email=email, **new)
            .on_conflict_do_update(
                index_elements=["org_id", "email"],
                index_where=text("accepted_at IS NULL"),
                set_={**new, "created_at": func.now()},
            )
            .returning(Invite.id)
        )
    except IntegrityError as error:
        if violated_constraint(error) == "fk_invites_invited_by_memberships":
            raise InviterRemovedError from None
        if error_code(error) == FOREIGN_KEY_VIOLATION:  # the role was deleted a moment ago
            raise UnknownRoleError from None
        raise
    assert invite_id is not None  # noqa: S101  (the statement always returns its row)
    # Look again: the person may have accepted an earlier invite while this one was being saved.
    await refuse_member(session, email)
    return NewInvite(id=invite_id, expires_at=expires_at, token=token)


async def accept_invite(
    engine: AsyncEngine, *, token: str, password: SecretStr, name: str | None
) -> UUID:
    """Join the organization and return its id. There is no tenant yet, see ADR 0003.

    A person with an account proves it with their password. If they could set a new one here, any
    admin could take over an account by inviting its owner.
    """
    token_hash = hash_token(token)
    async with engine.begin() as connection:
        email = await connection.scalar(FIND_INVITE_EMAIL, {"token_hash": token_hash})
        if email is None:
            raise InvalidInviteError
        account = (await connection.execute(FIND_LOGIN, {"email": email})).one_or_none()

    values = {"token_hash": token_hash, "user_id": None, "user_name": None, "password_hash": None}
    if account is not None:
        if not await verify_password(account.password_hash, password):
            raise WrongPasswordError
        values["user_id"] = account.user_id
    else:
        if name is None or len(password.get_secret_value()) < MIN_PASSWORD_LENGTH:
            raise NewAccountDetailsError
        values["user_name"] = name
        values["password_hash"] = await hash_password(password)

    # The function checks the invite again, because time has passed since the first look.
    async with engine.begin() as connection:
        org_id: UUID | None = await connection.scalar(ACCEPT_INVITE, values)
    if org_id is None:
        raise InvalidInviteError
    return org_id
