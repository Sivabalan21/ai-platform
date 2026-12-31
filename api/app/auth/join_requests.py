"""Asking to join an organization."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import Row, and_, delete, func, insert, or_, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.accounts import AccountProof, prove_account
from app.auth.invites import refuse_member
from app.auth.models import JoinRequest
from app.tenancy.current_org import set_current_org

REQUEST_LIFETIME = timedelta(days=30)
MAX_OPEN_REQUESTS = 200

FIND_JOIN_LINK = text("SELECT org_id, name FROM find_join_link(:token)")


class InvalidJoinLinkError(Exception):
    """Unknown, replaced or switched off. Callers must not say which."""


class AlreadyRequestedError(Exception):
    """This email already has an open request here."""


class TooManyRequestsError(Exception):
    """The organization has as many open requests as it may have."""


async def find_organization(transaction: AsyncSession, token: str) -> Row[tuple[UUID, str]]:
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
        await refuse_member(session, email)
        is_open = JoinRequest.status == "pending"
        same_email = select(JoinRequest.id).where(is_open, JoinRequest.email == email)
        if await session.scalar(same_email) is not None:
            raise AlreadyRequestedError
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
