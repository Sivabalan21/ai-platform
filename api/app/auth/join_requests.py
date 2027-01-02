"""Asking to join an organization, and answering such a request."""

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import Row, and_, delete, func, insert, or_, select, text, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.accounts import AccountProof, WrongPasswordError, prove_account
from app.auth.context import AuthContext
from app.auth.invites import (
    AlreadyMemberError,
    lock_weaker_invite,
    refuse_member,
    take_turns_for_email,
)
from app.auth.models import Invite, JoinRequest
from app.auth.passwords import verify_password
from app.auth.roles import UnknownRoleError, find_role_to_give
from app.auth.tokens import hash_token
from app.core.database import FOREIGN_KEY_VIOLATION, error_code
from app.tenancy.current_org import set_current_org

REQUEST_LIFETIME = timedelta(days=30)
MAX_OPEN_REQUESTS = 200
# How long an unconfirmed request blocks a new one. This also limits how many emails we send.
RESEND_AFTER = timedelta(minutes=5)

FIND_JOIN_LINK = text("SELECT org_id, name FROM find_join_link(:token)")
APPROVE = text("SELECT approve_join_request(:request_id, :role_id, :decided_by)")
FIND_JOIN_PASSWORD = text("SELECT find_join_password(:token_hash)")
CONFIRM_JOIN_EMAIL = text("SELECT confirm_join_email(:token_hash)")
REJECT = text("SELECT reject_join_request(:request_id, :decided_by)")


class InvalidJoinLinkError(Exception):
    """Unknown, replaced or switched off. Callers must not say which."""


class AlreadyRequestedError(Exception):
    """This email already has an open request here."""


class InvalidConfirmLinkError(Exception):
    """Unknown, used or replaced, or its request is closed. Callers must not say which."""


class EmailNotConfirmedError(Exception):
    """Nobody has shown yet that the email belongs to the person who asked."""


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
    email_verified: bool
    has_account: bool
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class SentRequest:
    id: UUID
    org_id: UUID
    organization: str
    # The secret for the email. None for somebody with an account, who has shown its password.
    token: str | None = field(repr=False)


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

    A request whose email was never confirmed makes room too. Otherwise a stranger could block
    this email for a month, and nobody could get a second email.
    """
    unconfirmed = and_(
        JoinRequest.email_verified_at.is_(None),
        JoinRequest.created_at <= func.now() - RESEND_AFTER,
    )
    replaceable = true() if proof.user_id is not None else unconfirmed
    dead = or_(
        JoinRequest.expires_at <= func.now(),
        and_(JoinRequest.email == email, JoinRequest.user_id.is_(None), replaceable),
    )
    await session.execute(delete(JoinRequest).where(JoinRequest.status == "pending", dead))


async def ask_to_join(
    engine: AsyncEngine, *, token: str, email: str, name: str, password: SecretStr
) -> SentRequest:
    """Store a request. This gives no access to anything."""
    # Look at the link first, so that nobody can make us do the slow password work without one.
    async with AsyncSession(engine) as session, session.begin():
        await find_organization(session, token)
    proof = await prove_account(engine, email=email, password=password, name=name)
    confirm_token = secrets.token_urlsafe(32) if proof.user_id is None else None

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
        request_id = await session.scalar(
            insert(JoinRequest)
            .values(
                org_id=organization.org_id,
                email=email,
                name=name,
                user_id=proof.user_id,
                password_hash=proof.password_hash,
                email_token_hash=hash_token(confirm_token) if confirm_token else None,
                expires_at=datetime.now(UTC) + REQUEST_LIFETIME,
            )
            .returning(JoinRequest.id)
        )
        assert request_id is not None  # noqa: S101  (the statement always returns its row)
        return SentRequest(
            id=request_id,
            org_id=organization.org_id,
            organization=str(organization.name),
            token=confirm_token,
        )


async def withdraw_request(engine: AsyncEngine, sent: SentRequest) -> None:
    """Delete a request whose email was not sent, so that the person can try again at once."""
    async with AsyncSession(engine) as session, session.begin():
        await set_current_org(session, sent.org_id)
        await session.execute(
            delete(JoinRequest).where(
                JoinRequest.id == sent.id, JoinRequest.email_verified_at.is_(None)
            )
        )


async def confirm_join_email(engine: AsyncEngine, *, token: str, password: SecretStr) -> str:
    """Mark the email as confirmed and return the organization's name.

    The password shows that the person who owns the mailbox is also the one who asked. By clicking
    alone, they could let a stranger in who used their address.
    """
    token_hash = {"token_hash": hash_token(token)}
    async with engine.begin() as connection:
        password_hash = await connection.scalar(FIND_JOIN_PASSWORD, token_hash)
    if password_hash is None:
        raise InvalidConfirmLinkError
    if not await verify_password(password_hash, password):
        raise WrongPasswordError
    async with engine.begin() as connection:
        organization = await connection.scalar(CONFIRM_JOIN_EMAIL, token_hash)
    if organization is None:
        raise InvalidConfirmLinkError
    return str(organization)


async def list_open_requests(
    session: AsyncSession, *, limit: int, offset: int
) -> list[OpenRequest]:
    """Requests that can still be answered, oldest first."""
    rows = await session.execute(
        select(
            JoinRequest.id,
            JoinRequest.email,
            JoinRequest.name,
            or_(JoinRequest.user_id.is_not(None), JoinRequest.email_verified_at.is_not(None)).label(
                "email_verified"
            ),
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
    if result == "not_verified":
        raise EmailNotConfirmedError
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
