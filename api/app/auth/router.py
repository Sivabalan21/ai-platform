"""Routes for accounts and login."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import select

from app.auth.accounts import WrongPasswordError
from app.auth.context import AuthDep
from app.auth.fields import (
    AnyPassword,
    Email,
    LoginEmail,
    Name,
    NewPassword,
    RequestBody,
    SecretToken,
)
from app.auth.login import (
    ChooseOrganizationError,
    InvalidLoginError,
    NotAMemberError,
    log_in,
)
from app.auth.refresh import InvalidRefreshTokenError, log_out, refresh_login
from app.auth.roles import permissions_of_member
from app.auth.signup import (
    EmailTakenError,
    InvalidSignupLinkError,
    confirm_signup,
    request_signup,
)
from app.auth.tokens import ACCESS_TOKEN_LIFETIME, TokenPair
from app.core.dependencies import EngineDep, RedisDep, SettingsDep
from app.email import messages
from app.email.limits import limit_emails
from app.email.mailer import MailerDep, send_or_refuse
from app.limits.dependencies import LimitCaller
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, Organization, Role, User

router = APIRouter(prefix="/auth", tags=["auth"])


class SignupRequest(RequestBody):
    organization_name: Name
    name: Name
    email: Email
    password: NewPassword


class SignupResponse(BaseModel):
    email: str  # where the link went, written the way we store it


@router.post("/signup", status_code=status.HTTP_202_ACCEPTED, dependencies=[LimitCaller])
async def signup(
    body: SignupRequest,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> SignupResponse:
    """Email a link that creates the organization. Until it is used, nothing exists."""
    await limit_emails(redis, settings, body.email)
    try:
        token = await request_signup(
            engine,
            org_name=body.organization_name,
            email=body.email,
            user_name=body.name,
            password=body.password,
        )
    except EmailTakenError:
        raise email_taken() from None
    await send_or_refuse(mailer, body.email, messages.confirm_signup(settings.public_url, token))
    return SignupResponse(email=body.email)


def email_taken() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")


class ConfirmRequest(RequestBody):
    token: SecretToken
    password: AnyPassword  # the one chosen at signup


class ConfirmSignupResponse(BaseModel):
    user_id: UUID
    organization_id: UUID


@router.post("/confirm-signup", status_code=status.HTTP_201_CREATED, dependencies=[LimitCaller])
async def confirm(body: ConfirmRequest, engine: EngineDep) -> ConfirmSignupResponse:
    """Create the organization. The caller becomes its first admin and can then log in."""
    try:
        created = await confirm_signup(
            engine, token=body.token.get_secret_value(), password=body.password
        )
    except InvalidSignupLinkError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This link is not valid any more. Log in if you used it already, or sign up again",
        ) from None
    except WrongPasswordError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This is not the password you chose at signup"
        ) from None
    except EmailTakenError:
        raise email_taken() from None
    return ConfirmSignupResponse(user_id=created.user_id, organization_id=created.org_id)


class LoginRequest(RequestBody):
    """Looser than signup on purpose: a wrong format is just a login that fails."""

    email: LoginEmail
    password: AnyPassword
    organization_id: UUID | None = None  # needed only by people in several organizations


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105  (the name of the scheme, not a secret)
    expires_in: int
    organization_id: UUID


def token_response(tokens: TokenPair, response: Response) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"  # browsers and proxies must not keep tokens
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
        organization_id=tokens.org_id,
    )


@router.post("/login", dependencies=[LimitCaller])
async def login(
    body: LoginRequest, engine: EngineDep, settings: SettingsDep, response: Response
) -> TokenResponse:
    """Log in to one organization.

    A person in several gets 409 with the list, and sends the request again with organization_id.
    """
    try:
        tokens = await log_in(
            engine,
            settings.secret_key,
            email=body.email,
            password=body.password,
            org_id=body.organization_id,
        )
    except InvalidLoginError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password") from None
    except NotAMemberError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Not a member of this organization"
        ) from None
    except ChooseOrganizationError as choice:
        organizations = [
            {"id": str(organization.id), "name": organization.name}
            for organization in choice.organizations
        ]
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"message": "Choose an organization", "organizations": organizations},
        ) from None
    return token_response(tokens, response)


class RefreshTokenRequest(RequestBody):
    refresh_token: SecretToken


@router.post("/refresh")
async def refresh(
    body: RefreshTokenRequest, engine: EngineDep, settings: SettingsDep, response: Response
) -> TokenResponse:
    """Swap a refresh token for a new pair. Each one works once; using it again ends the login."""
    try:
        tokens = await refresh_login(
            engine, settings.secret_key, body.refresh_token.get_secret_value()
        )
    except InvalidRefreshTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Please log in again") from None
    return token_response(tokens, response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(body: RefreshTokenRequest, engine: EngineDep) -> None:
    """End this login. The answer is the same for an unknown token."""
    await log_out(engine, body.refresh_token.get_secret_value())


class MeResponse(BaseModel):
    user_id: UUID
    email: str
    name: str
    organization_id: UUID
    organization_name: str
    role: str
    permissions: list[str]  # so that the web app shows only what will work


@router.get("/me")
async def me(auth: AuthDep, session: TenantSession) -> MeResponse:
    """Who the token belongs to, in which organization, and their role there right now."""
    result = await session.execute(
        select(
            User.email,
            User.name,
            Organization.name.label("organization_name"),
            Role.name.label("role"),
        )
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        .join(Organization, Organization.id == Membership.org_id)
        .join(Role, Role.id == Membership.role_id)
        .where(Membership.user_id == auth.user_id, Membership.org_id == auth.org_id)
    )
    row = result.one()
    return MeResponse(
        user_id=auth.user_id,
        email=row.email,
        name=row.name,
        organization_id=auth.org_id,
        organization_name=row.organization_name,
        role=row.role,
        permissions=sorted(await permissions_of_member(session, auth.user_id)),
    )
