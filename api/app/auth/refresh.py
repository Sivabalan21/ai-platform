"""Swaps a refresh token for a new pair, and ends logins."""

import logging
from datetime import UTC, datetime
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.auth.models import RefreshToken, RefreshTokenFamily
from app.auth.refresh_decision import PresentedToken, RefreshDecision, decide_refresh
from app.auth.tokens import (
    TokenPair,
    add_refresh_token,
    create_access_token,
    hash_token,
)
from app.tenancy.current_org import set_current_org

logger = logging.getLogger(__name__)

FIND_ORG = text("SELECT find_refresh_token_org(:token_hash)")


class InvalidRefreshTokenError(Exception):
    """Unknown, expired, revoked or reused. Callers must not say which."""


async def enter_token_org(connection: AsyncConnection, token_hash: str) -> UUID | None:
    """Limit the transaction to the token's organization. Return None for an unknown token."""
    org_id: UUID | None = await connection.scalar(FIND_ORG, {"token_hash": token_hash})
    if org_id is not None:
        await set_current_org(connection, org_id)
    return org_id


async def revoke_family(connection: AsyncConnection, family_id: UUID) -> None:
    await connection.execute(
        update(RefreshTokenFamily)
        .where(RefreshTokenFamily.id == family_id, RefreshTokenFamily.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


async def rotate(
    connection: AsyncConnection, secret_key: SecretStr, token_hash: str
) -> TokenPair | None:
    """Return a new pair, or None when the token is refused.

    It returns instead of raising, because an exception would roll back the revocation.
    """
    org_id = await enter_token_org(connection, token_hash)
    if org_id is None:
        return None

    # FOR UPDATE makes a second request in the same family wait here until this one commits, and
    # then see its changes. Otherwise two requests could both find the token unused.
    # Lock the family before touching the token. Removing a member deletes them in this order too,
    # and two transactions that lock in opposite orders can block each other forever.
    token_family = select(RefreshToken.family_id).where(RefreshToken.token_hash == token_hash)
    family = await connection.execute(
        select(
            RefreshTokenFamily.id.label("family_id"),
            RefreshTokenFamily.user_id,
            RefreshTokenFamily.revoked_at,
            RefreshTokenFamily.expires_at,
        )
        .where(RefreshTokenFamily.id == token_family.scalar_subquery())
        .with_for_update()
    )
    row = family.one_or_none()
    if row is None:  # the member was removed a moment ago
        return None
    # A separate query, because the one above does not see what changed while it waited.
    used_at = await connection.scalar(
        select(RefreshToken.used_at).where(RefreshToken.token_hash == token_hash)
    )

    now = datetime.now(UTC)
    presented = PresentedToken(
        used_at=used_at, family_revoked_at=row.revoked_at, family_expires_at=row.expires_at
    )
    match decide_refresh(presented, now):
        case RefreshDecision.REJECT:
            return None
        case RefreshDecision.REVOKE_FAMILY:
            await revoke_family(connection, row.family_id)
            logger.warning("refresh token reused, login ended: org=%s user=%s", org_id, row.user_id)
            return None
        case RefreshDecision.ROTATE:
            await connection.execute(
                update(RefreshToken)
                .where(RefreshToken.token_hash == token_hash)
                .values(used_at=now)
            )
            return TokenPair(
                access_token=create_access_token(secret_key, user_id=row.user_id, org_id=org_id),
                refresh_token=await add_refresh_token(
                    connection, org_id=org_id, family_id=row.family_id
                ),
                org_id=org_id,
            )


async def refresh_login(engine: AsyncEngine, secret_key: SecretStr, token: str) -> TokenPair:
    async with engine.begin() as connection:
        tokens = await rotate(connection, secret_key, hash_token(token))
    if tokens is None:  # raised only now, after the transaction has committed
        raise InvalidRefreshTokenError
    return tokens


async def log_out(engine: AsyncEngine, token: str) -> None:
    """End the login that the token belongs to. An unknown token is not an error."""
    token_hash = hash_token(token)
    async with engine.begin() as connection:
        if await enter_token_org(connection, token_hash) is None:
            return
        family_id = await connection.scalar(
            select(RefreshToken.family_id).where(RefreshToken.token_hash == token_hash)
        )
        if family_id is not None:
            await revoke_family(connection, family_id)
