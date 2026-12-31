"""Asking to join an organization, and answering such a request."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import Row, and_, delete, func, insert, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.accounts import AccountProof, prove_account
from app.auth.context import AuthContext
from app.auth.invites import (
    AlreadyMemberError,
    lock_weaker_invite,
    refuse_member,
    take_turns_for_email,
)
from app.auth.models import Invite, JoinRequest
from app.auth.roles import UnknownRoleError, find_role_to_give
from app.core.database import FOREIGN_KEY_VIOLATION, error_code
from app.tenancy.current_org import set_current_org

REQUEST_LIFETIME = timedelta(days=30)
MAX_OPEN_REQUESTS = 200

FIND_JOIN_LINK = text("SELECT org_id, name FROM find_join_link(:token)")
APPROVE = text("SELECT approve_join_request(:request_id, :role_id, :decided_by)")
REJECT = text("SELECT reject_join_request(:request_id, :decided_by)")


class InvalidJoinLinkError(Exception):
    """Unknown, replaced or switched off. Callers must not say which."""


class AlreadyRequestedError(Exception):
    """This email already has an open request here."""


class TooManyRequestsError(Exception):
    """The organization has as many open requests as it may have."""


class RequestNotOpenError(Exception):
    """Unknown, answered or expired, or it belongs to another organization."""


class EmailTakenError(Exception):
    """Somebody created an account with this email after the request was sent."""


@dataclass(frozen=True)
class OpenRequest:
    id: UUID
    email: str
    name: str
    has_account: bool
    created_at: datetime
    expires_at: datetime


async def find_organization(transaction: AsyncSession, token: str) -> Row[tuple[UUID, str]]:
    if "\x00" in token:  # Postgres cannot store a zero byte, so asking it would be an error
        raise InvalidJoinLinkError
    link = (await transaction.execute(FIND_JOIN_LINK, {"token": token})).one_or_none()
    if link is None:
        raise InvalidJoinLinkError
    return link


async def delete_dead_requests(session: AsyncSession, email: str, proof: AccountProof) -> None:
    """Delete what can never be approved: expired requests, which also removes their password
    hashes, and an earlier request of this person from before they had an account.
    """
    dead = JoinRequest.expires_at <= func.now()
    if proof.user_id is not None:
        dead = or_(dead, and_(JoinRequest.email == email, JoinRequest.user_id.is_(None)))
    await session.execute(delete(JoinRequest).where(JoinRequest.status == "pending", dead))


async def ask_to_join(
    engine: AsyncEngine, *, token: str, email: str, name: str, password: SecretStr
) -> str:
    """Store a request and return the organization's name. This gives no access to anything."""
    # Look at the link first, so that nobody can make us do the slow password work without one.
    async with AsyncSession(engine) as session, session.begin():
        await find_organization(session, token)
    proof = await prove_account(engine, email=email, password=password, name=name)

    async with AsyncSession(engine) as session, session.begin():
        # Look again, because the link may have been switched off in the meantime.
        organization = await find_organization(session, token)
        await set_current_org(session, organization.org_id)
        # Requests to one organization take turns, or two could both pass the checks below.
        lock = func.hashtextextended(f"join requests {organization.org_id}", 0)
        await session.execute(select(func.pg_advisory_xact_lock(lock)))

        await delete_dead_requests(session, email, proof)
        is_open = JoinRequest.status == "pending"
        same_email = select(JoinRequest.id).where(is_open, JoinRequest.email == email)
        if await session.scalar(same_email) is not None:
            raise AlreadyRequestedError
        # Only after the check above: if the request is approved at this moment, one of the two
        # checks still sees it.
        await refuse_member(session, email)
        count = await session.scalar(select(func.count(JoinRequest.id)).where(is_open))
        if (count or 0) >= MAX_OPEN_REQUESTS:
            raise TooManyRequestsError
        await session.execute(
            insert(JoinRequest).values(
                org_id=organization.org_id,
                email=email,
                name=name,
                user_id=proof.user_id,
                password_hash=proof.password_hash,
                expires_at=datetime.now(UTC) + REQUEST_LIFETIME,
            )
        )
        return str(organization.name)


async def list_open_requests(
    session: AsyncSession, *, limit: int, offset: int
) -> list[OpenRequest]:
    """Requests that can still be answered, oldest first."""
    rows = await session.execute(
        select(
            JoinRequest.id,
            JoinRequest.email,
            JoinRequest.name,
            JoinRequest.user_id.is_not(None).label("has_account"),
            JoinRequest.created_at,
            JoinRequest.expires_at,
        )
        .where(JoinRequest.status == "pending", JoinRequest.expires_at > func.now())
        .order_by(JoinRequest.created_at, JoinRequest.id)
        .limit(limit)
        .offset(offset)
    )
    return [OpenRequest(**row._mapping) for row in rows]


async def approve_request(
    session: AsyncSession, auth: AuthContext, request_id: UUID, role_name: str
) -> str:
    """Let the person in with this role, and return their email."""
    role_id = await find_role_to_give(session, auth.user_id, role_name)
    email = await session.scalar(
        select(JoinRequest.email).where(
            JoinRequest.id == request_id, JoinRequest.status == "pending"
        )
    )
    if email is None:
        raise RequestNotOpenError
    await take_turns_for_email(session, auth.org_id, email)
    # Approving also cancels an open invite, so the same rule applies as for cancelling.
    await lock_weaker_invite(session, auth, Invite.email == email)
    # Only now, because we may have waited for the person to accept that invite.
    await refuse_member(session, email)
    values = {"request_id": request_id, "role_id": role_id, "decided_by": auth.user_id}
    try:
        # The function looks at the request again, because another admin may have been faster.
        result = await session.scalar(APPROVE, values)
    except IntegrityError as error:
        if error_code(error) == FOREIGN_KEY_VIOLATION:  # the role was deleted a moment ago
            raise UnknownRoleError from None
        raise
    if result == "email_taken":
        raise EmailTakenError
    if result == "already_member":
        raise AlreadyMemberError
    if result != "approved":
        raise RequestNotOpenError
    return email


async def reject_request(session: AsyncSession, auth: AuthContext, request_id: UUID) -> None:
    """Close the request. The person may ask again while the link is on."""
    values = {"request_id": request_id, "decided_by": auth.user_id}
    if not await session.scalar(REJECT, values):
        raise RequestNotOpenError
