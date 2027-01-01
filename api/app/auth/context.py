"""The authenticated caller, taken from the access token of the request."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from app.auth.tokens import ALGORITHM
from app.core.dependencies import SettingsDep

# Reads "Authorization: Bearer <token>", and adds the Authorize button to /docs.
# auto_error is off so that every failure gets the same answer from us.
BearerDep = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


# Clocks of two servers are never exactly equal, and a clock can be set back a little. Without this,
# a new token can look as if it was made in the future.
CLOCK_DIFFERENCE = timedelta(seconds=10)


@dataclass(frozen=True)
class AuthContext:
    user_id: UUID
    org_id: UUID


class InvalidAccessTokenError(Exception):
    """Forged, expired or not an access token."""


def not_authenticated() -> HTTPException:
    """One answer for every reason, so that it does not help someone who is guessing."""
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        "Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


def read_access_token(secret_key: SecretStr, token: str) -> AuthContext:
    """Check the signature and expiry, then return who the token was made for."""
    try:
        claims = jwt.decode(
            token,
            secret_key.get_secret_value(),
            # Fixed here. A token must not choose how it is checked: it could say "none".
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "org_id"]},
            leeway=CLOCK_DIFFERENCE,
        )
        return AuthContext(user_id=UUID(claims["sub"]), org_id=UUID(claims["org_id"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise InvalidAccessTokenError from None


def get_auth_context(credentials: BearerDep, settings: SettingsDep) -> AuthContext:
    """The tenant comes only from the signed token, never from a header the caller can choose."""
    if credentials is None:
        raise not_authenticated()
    try:
        return read_access_token(settings.secret_key, credentials.credentials)
    except InvalidAccessTokenError:
        raise not_authenticated() from None


AuthDep = Annotated[AuthContext, Depends(get_auth_context)]
