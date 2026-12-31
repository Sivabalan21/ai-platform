"""Creates access and refresh tokens."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from pydantic import SecretStr
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.auth.models import RefreshToken, RefreshTokenFamily

ALGORITHM = "HS256"
ACCESS_TOKEN_LIFETIME = timedelta(minutes=15)
# Counted from login. Refreshing does not extend it, so a stolen login cannot live forever.
LOGIN_LIFETIME = timedelta(days=30)


def create_access_token(secret_key: SecretStr, *, user_id: UUID, org_id: UUID) -> str:
    """Return a signed JWT. Anyone can read what is inside, but only we can create one.

    It has no role, because a role can change before the token expires.
    """
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "org_id": str(org_id),
        "iat": now,
        "exp": now + ACCESS_TOKEN_LIFETIME,
    }
    return jwt.encode(claims, secret_key.get_secret_value(), algorithm=ALGORITHM)


def hash_refresh_token(token: str) -> str:
    """SHA-256 is enough here. Passwords need slow argon2 because people choose guessable ones,
    but nobody can guess 32 random bytes."""
    return hashlib.sha256(token.encode()).hexdigest()


async def start_token_family(connection: AsyncConnection, *, user_id: UUID, org_id: UUID) -> str:
    """Record a new login and return its first refresh token, which is never stored itself.

    The transaction must already be limited to org_id.
    """
    family_id = uuid4()
    token = secrets.token_urlsafe(32)
    await connection.execute(
        insert(RefreshTokenFamily).values(
            id=family_id,
            org_id=org_id,
            user_id=user_id,
            expires_at=datetime.now(UTC) + LOGIN_LIFETIME,
        )
    )
    await connection.execute(
        insert(RefreshToken).values(
            token_hash=hash_refresh_token(token), org_id=org_id, family_id=family_id
        )
    )
    return token
