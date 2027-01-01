"""Logging in with Google, and deciding which of our users a Google account belongs to.

Authlib does the protocol: state, nonce, PKCE, and checking the ID token. See ADR 0004 for why an
existing account is linked only with its password.
"""

import re
import secrets
from datetime import timedelta
from uuid import UUID

import httpx2
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.starlette_client import OAuth, StarletteOAuth2App
from fastapi import Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.fields import normalize_email
from app.auth.login import FIND_LOGIN, check_password
from app.auth.tokens import hash_token
from app.core.config import Settings

DISCOVERY_URL = "https://accounts.google.com/.well-known/openid-configuration"
# For logging in at Google, and for the extra step that may follow.
STEP_LIFETIME = timedelta(minutes=10)

FIND_GOOGLE_USER = text("SELECT find_google_user(:subject)")
LINK_GOOGLE_ACCOUNT = text("SELECT link_google_account(:subject, :user_id, :email)")
ACCEPT_GOOGLE_INVITE = text("SELECT accept_google_invite(:token_hash, :subject, :email, :name)")


# Anybody can put any text after "?error=" in our callback URL, so log only codes we know.
KNOWN_ERROR_CODES = (
    "access_denied",  # the person cancelled
    "bad_signature",
    "expired_token",  # also when our clock is wrong
    "invalid_claim",
    "invalid_client",  # our client id or secret is wrong
    "invalid_grant",
    "invalid_id_token",
    "invalid_request",
    "mismatching_state",  # expired, or started in another browser
    "redirect_uri_mismatch",
    "server_error",
    "temporarily_unavailable",
    "unauthorized_client",
)
INVITE_STATE = "invite."


class GoogleLoginFailedError(Exception):
    """Cancelled, expired, or an answer that is not from Google. Its text is safe to log, but
    callers need not say which."""


class GoogleUnavailableError(Exception):
    """Google cannot be reached. Its text is safe to log."""


class EmailNotVerifiedError(Exception):
    """Google does not confirm that the person owns this email."""


class InvalidTicketError(Exception):
    """Unknown, used or expired."""


class AlreadyLinkedError(Exception):
    """The account is linked to another Google account."""


class AccountNotLinkedError(Exception):
    """The email has an account with a password. It has to be linked first."""


class InvalidGoogleInviteError(Exception):
    """Unknown, used or expired invite, or one that was sent to another email."""


class GooglePerson(BaseModel):
    """Who Google says this is. subject never changes, but people can change their email."""

    subject: str
    email: str
    name: str


def create_google_client(
    settings: Settings, redis: Redis, transport: httpx2.AsyncBaseTransport | None = None
) -> StarletteOAuth2App | None:
    """Return None when Google login is not set up. Tests pass a transport that plays Google."""
    client_secret = settings.google_client_secret.get_secret_value()
    if not settings.google_client_id or not client_secret:
        return None
    client_options: dict[str, object] = {
        "scope": "openid email profile",
        "code_challenge_method": "S256",  # PKCE
        "timeout": 10,
    }
    if transport is not None:
        client_options["transport"] = transport
    # With a cache, the nonce and the PKCE secret stay in Redis. The cookie only proves that the
    # same browser started the login.
    client = OAuth(cache=redis).register(
        "google",
        client_id=settings.google_client_id,
        client_secret=client_secret,
        server_metadata_url=DISCOVERY_URL,
        client_kwargs=client_options,
    )
    client.framework.expires_in = int(STEP_LIFETIME.total_seconds())
    return client


def failure_reason(error: Exception) -> str:
    """The kind of error. The full text can contain what somebody put in the URL."""
    kind = type(error).__name__
    if isinstance(error, AuthlibBaseError) and error.error in KNOWN_ERROR_CODES:
        return f"{kind} {error.error}"
    return kind


async def redirect_to_google(
    client: StarletteOAuth2App, request: Request, redirect_url: str, *, for_invite: bool
) -> RedirectResponse:
    """Send the browser to Google. redirect_url is where Google sends it back to."""
    # Google returns the state unchanged, and Authlib refuses one that this browser did not start.
    # So each open tab can carry its own purpose in it.
    state = (INVITE_STATE if for_invite else "") + secrets.token_urlsafe(32)
    try:
        # Without select_account, a person with several Google accounts may not get to choose.
        return await client.authorize_redirect(
            request, redirect_url, prompt="select_account", state=state
        )
    except (httpx2.HTTPError, ValueError) as error:  # ValueError: the answer was not JSON
        raise GoogleUnavailableError(failure_reason(error)) from None


def is_for_invite(request: Request) -> bool:
    """Call this after read_answer, which checks the state."""
    return request.query_params.get("state", "").startswith(INVITE_STATE)


def clean_name(name: object, email: str) -> str:
    """Google's name as our own name rules allow it, or the first part of the email."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", name if isinstance(name, str) else "").strip()
    return (cleaned or email.partition("@")[0])[:100].strip()


async def read_answer(client: StarletteOAuth2App, request: Request) -> GooglePerson:
    """Swap the code in the URL for an ID token, and return who it was made for.

    Authlib checks the state, the signature with Google's public keys, the issuer, that the token
    was made for our app, the expiry and the nonce.
    """
    try:
        token = await client.authorize_access_token(request)
    except AuthlibBaseError as error:
        reason = failure_reason(error)
        if "error" in request.query_params:
            # Anybody can open such a URL, so it must not look like an answer from Google itself.
            reason = f"the callback URL said {reason}"
        raise GoogleLoginFailedError(reason) from None
    except (httpx2.HTTPError, ValueError) as error:  # ValueError: the answer was not JSON
        raise GoogleUnavailableError(failure_reason(error)) from None
    claims = token.get("userinfo")  # set only when there was an ID token
    if not claims:
        raise GoogleLoginFailedError("no ID token")
    if claims.get("email_verified") is not True or not claims.get("email"):
        raise EmailNotVerifiedError
    email = normalize_email(claims["email"])
    return GooglePerson(
        subject=claims["sub"], email=email, name=clean_name(claims.get("name"), email)
    )


def ticket_key(ticket: str) -> str:
    return f"google_ticket:{hash_token(ticket)}"


async def create_ticket(redis: Redis, person: GooglePerson) -> str:
    """Remember a finished Google login, so that the person can take one more step."""
    ticket = secrets.token_urlsafe(32)
    await redis.set(ticket_key(ticket), person.model_dump_json(), ex=STEP_LIFETIME)
    return ticket


async def read_ticket(redis: Redis, ticket: str) -> GooglePerson:
    """This does not use the ticket up, because a mistyped password should not end the login."""
    saved = await redis.get(ticket_key(ticket))
    if saved is None:
        raise InvalidTicketError
    return GooglePerson.model_validate_json(saved)


async def use_up_ticket(redis: Redis, ticket: str) -> None:
    """Call this last. Of two requests with the same ticket, only one gets past here."""
    if await redis.delete(ticket_key(ticket)) != 1:
        raise InvalidTicketError


async def find_linked_user(engine: AsyncEngine, person: GooglePerson) -> UUID | None:
    """Look only at the subject. An email can later belong to somebody else."""
    async with engine.begin() as connection:
        user_id: UUID | None = await connection.scalar(
            FIND_GOOGLE_USER, {"subject": person.subject}
        )
    return user_id


async def has_password_account(engine: AsyncEngine, person: GooglePerson) -> bool:
    async with engine.begin() as connection:
        return (await connection.execute(FIND_LOGIN, {"email": person.email})).first() is not None


async def link_account(engine: AsyncEngine, person: GooglePerson, password: SecretStr) -> UUID:
    """Connect the Google account to the existing account with the same email.

    Signup does not verify emails, so somebody else may have created that account. Only its
    password shows that both belong to the same person.
    """
    user_id = await check_password(engine, person.email, password)
    async with engine.begin() as connection:
        linked = await connection.scalar(
            LINK_GOOGLE_ACCOUNT,
            {"subject": person.subject, "user_id": user_id, "email": person.email},
        )
    if not linked:
        raise AlreadyLinkedError
    return user_id


async def accept_invite_with_google(
    engine: AsyncEngine, person: GooglePerson, invite_token: str
) -> tuple[UUID, UUID]:
    """Join an organization, with a new account if needed. Return the user and organization."""
    if await find_linked_user(engine, person) is None and await has_password_account(
        engine, person
    ):
        raise AccountNotLinkedError
    async with engine.begin() as connection:
        org_id: UUID | None = await connection.scalar(
            ACCEPT_GOOGLE_INVITE,
            {"token_hash": hash_token(invite_token), **person.model_dump()},
        )
    user_id = await find_linked_user(engine, person)
    if org_id is None or user_id is None:
        raise InvalidGoogleInviteError
    return user_id, org_id
