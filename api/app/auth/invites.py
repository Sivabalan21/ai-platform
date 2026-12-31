"""Inviting people to an organization, and accepting an invite."""

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.context import AuthContext
from app.auth.fields import MIN_PASSWORD_LENGTH
from app.auth.login import FIND_LOGIN
from app.auth.models import Invite
from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import hash_token
from app.tenancy.models import Membership, Role, RolePermission, User

INVITE_LIFETIME = timedelta(days=7)

FIND_INVITE_EMAIL = text("SELECT find_invite_email(:token_hash)")
ACCEPT_INVITE = text("SELECT accept_invite(:token_hash, :user_id, :user_name, :password_hash)")


class UnknownRoleError(Exception):
    """The organization has no role with this name."""


class RoleTooPowerfulError(Exception):
    """The role can do something that the person inviting cannot."""


class AlreadyMemberError(Exception):
    """The email already belongs to a member of this organization."""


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


async def find_role_to_give(session: AsyncSession, giver_id: UUID, role_name: str) -> UUID:
    """Return the role's id. Nobody may give a role that can do more than their own."""
    role_ids = (await session.scalars(select(Role.id).where(Role.name == role_name))).all()
    if len(role_ids) != 1:
        raise UnknownRoleError
    [role_id] = role_ids

    own_permissions = (
        select(RolePermission.permission)
        .join(Membership, Membership.role_id == RolePermission.role_id)
        .where(Membership.user_id == giver_id)
    )
    extra = select(RolePermission.permission).where(
        RolePermission.role_id == role_id, RolePermission.permission.not_in(own_permissions)
    )
    if (await session.scalars(extra)).first() is not None:
        raise RoleTooPowerfulError
    return role_id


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
    await refuse_member(session, email)

    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + INVITE_LIFETIME
    new = {
        "role_id": role_id,
        "token_hash": hash_token(token),
        "invited_by": auth.user_id,
        "expires_at": expires_at,
    }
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
