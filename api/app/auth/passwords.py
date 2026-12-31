"""Password hashing with argon2id."""

import asyncio

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from pydantic import SecretStr


async def hash_password(password: SecretStr) -> str:
    """Return a salted hash. The text also stores the settings needed to check it later.

    Argon2 is slow and uses 64 MiB on purpose, to make guessing expensive. It runs in a thread so
    that other requests are not blocked meanwhile.
    """
    return await asyncio.to_thread(PasswordHasher().hash, password.get_secret_value())


async def verify_password(password_hash: str, password: SecretStr) -> bool:
    try:
        return await asyncio.to_thread(
            PasswordHasher().verify, password_hash, password.get_secret_value()
        )
    except VerifyMismatchError:
        return False
