"""Creates an organization together with its first admin.

Signing up only stores what the person typed. The account is created when they open the link from
the email and enter the same password, so every account has an email that its owner confirmed.
"""

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.accounts import WrongPasswordError
from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import hash_token

SIGNUP_LIFETIME = timedelta(hours=24)

REQUEST_SIGNUP = text(
    "SELECT request_signup("
    ":token_hash, :email, :slug, :org_name, :user_name, :password_hash, :expires_at)"
)
FIND_SIGNUP_PASSWORD = text("SELECT find_signup_password(:token_hash)")
CONFIRM_SIGNUP = text("SELECT new_user_id, new_org_id FROM confirm_signup(:token_hash)")


class EmailTakenError(Exception):
    """The email already has an account."""


class InvalidSignupLinkError(Exception):
    """Unknown, used or expired. Callers must not say which."""


@dataclass(frozen=True)
class NewOrganization:
    user_id: UUID
    org_id: UUID


def make_slug(name: str) -> str:
    """Turn "Acme A" into something like "acme-a-3f9c2b1e".

    The random ending lets two companies share a name, without telling either about the other.
    """
    words = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return f"{words or 'org'}-{secrets.token_hex(4)}"


async def request_signup(
    engine: AsyncEngine, *, org_name: str, email: str, user_name: str, password: SecretStr
) -> str:
    """Store the signup and return the secret for the email. No account exists yet.

    There is no tenant yet, so this cannot use the tenant session. See ADR 0003.
    """
    token = secrets.token_urlsafe(32)
    password_hash = await hash_password(password)  # before the transaction, because it is slow
    async with engine.begin() as connection:
        result = await connection.scalar(
            REQUEST_SIGNUP,
            {
                "token_hash": hash_token(token),
                "email": email,
                "slug": make_slug(org_name),
                "org_name": org_name,
                "user_name": user_name,
                "password_hash": password_hash,
                "expires_at": datetime.now(UTC) + SIGNUP_LIFETIME,
            },
        )
    if result == "email_taken":
        raise EmailTakenError
    return token


async def confirm_signup(
    engine: AsyncEngine, *, token: str, password: SecretStr
) -> NewOrganization:
    """Create everything in one transaction, or raise and create nothing.

    The link alone is not enough. Otherwise somebody could sign up with a stranger's email, and
    the stranger's click would create an account whose password the other one knows.
    """
    token_hash = hash_token(token)
    async with engine.begin() as connection:
        password_hash = await connection.scalar(FIND_SIGNUP_PASSWORD, {"token_hash": token_hash})
    if password_hash is None:
        raise InvalidSignupLinkError
    if not await verify_password(password_hash, password):
        raise WrongPasswordError
    async with engine.begin() as connection:
        row = (await connection.execute(CONFIRM_SIGNUP, {"token_hash": token_hash})).one_or_none()
    if row is None:  # used or expired since the first look
        raise InvalidSignupLinkError
    if row.new_user_id is None:
        raise EmailTakenError
    return NewOrganization(user_id=row.new_user_id, org_id=row.new_org_id)
