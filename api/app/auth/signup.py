"""Creates an organization together with its first admin."""

import re
import secrets
from dataclasses import dataclass
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.passwords import hash_password

SIGN_UP = text(
    "SELECT new_user_id, new_org_id "
    "FROM sign_up(:slug, :org_name, :email, :user_name, :password_hash)"
)


class EmailTakenError(Exception):
    """The email already has an account."""


@dataclass(frozen=True)
class NewOrganization:
    user_id: UUID
    org_id: UUID
    slug: str


def make_slug(name: str) -> str:
    """Turn "Acme A" into something like "acme-a-3f9c2b1e".

    The random ending lets two companies share a name, without telling either about the other.
    """
    words = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return f"{words or 'org'}-{secrets.token_hex(4)}"


async def sign_up(
    engine: AsyncEngine, *, org_name: str, email: str, user_name: str, password: SecretStr
) -> NewOrganization:
    """Create everything in one transaction, or raise EmailTakenError and create nothing.

    There is no tenant yet, so this cannot use the tenant session. See ADR 0003.
    """
    slug = make_slug(org_name)
    password_hash = await hash_password(password)  # before the transaction, because it is slow
    async with engine.begin() as connection:
        result = await connection.execute(
            SIGN_UP,
            {
                "slug": slug,
                "org_name": org_name,
                "email": email,
                "user_name": user_name,
                "password_hash": password_hash,
            },
        )
        row = result.one_or_none()
    if row is None:
        raise EmailTakenError
    return NewOrganization(user_id=row.new_user_id, org_id=row.new_org_id, slug=slug)
