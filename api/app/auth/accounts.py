"""Proves who somebody is before they join an organization, by invite or by asking."""

from dataclasses import dataclass, field
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.fields import MIN_PASSWORD_LENGTH
from app.auth.login import FIND_LOGIN
from app.auth.passwords import hash_password, verify_password


class WrongPasswordError(Exception):
    """The email already has an account, and this is not its password."""


class NewAccountDetailsError(Exception):
    """A new account needs a name and a long enough password."""


@dataclass(frozen=True)
class AccountProof:
    """Either an existing account whose password was right, or the hash for a new account."""

    user_id: UUID | None = None
    password_hash: str | None = field(default=None, repr=False)


async def prove_account(
    engine: AsyncEngine, *, email: str, password: SecretStr, name: str | None
) -> AccountProof:
    """A person with an account proves it with their password.

    If they could set a new one here, anybody could take over an account by using its email.
    """
    async with engine.begin() as connection:
        account = (await connection.execute(FIND_LOGIN, {"email": email})).one_or_none()
    # The slow password work happens here, while no database connection is held.
    if account is not None:
        if not await verify_password(account.password_hash, password):
            raise WrongPasswordError
        return AccountProof(user_id=account.user_id)
    if name is None or len(password.get_secret_value()) < MIN_PASSWORD_LENGTH:
        raise NewAccountDetailsError
    return AccountProof(password_hash=await hash_password(password))
