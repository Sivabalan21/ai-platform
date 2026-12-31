"""Routes for accounts and login."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
)
from sqlalchemy import select

from app.auth.context import AuthDep
from app.auth.login import (
    ChooseOrganizationError,
    InvalidLoginError,
    NotAMemberError,
    log_in,
)
from app.auth.refresh import InvalidRefreshTokenError, log_out, refresh_login
from app.auth.signup import EmailTakenError, sign_up
from app.auth.tokens import ACCESS_TOKEN_LIFETIME, TokenPair
from app.core.dependencies import EngineDep, SettingsDep
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, Organization, Role, User

router = APIRouter(prefix="/auth", tags=["auth"])

# No control characters: Postgres cannot store a zero byte, and names appear in logs and emails.
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
# The upper limit stops very long passwords from being used to keep the server busy.
NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=128)]


class RequestBody(BaseModel):
    """Refuses unknown fields, so a misspelled one is an error instead of being ignored."""

    model_config = ConfigDict(extra="forbid")


class SignupRequest(RequestBody):
    organization_name: Name
    name: Name
    email: Email
    password: NewPassword


class SignupResponse(BaseModel):
    user_id: UUID
    organization_id: UUID
    organization_slug: str


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def signup(body: SignupRequest, engine: EngineDep) -> SignupResponse:
    """Create an organization. The caller becomes its first admin and can then log in."""
    try:
        created = await sign_up(
            engine,
            org_name=body.organization_name,
            email=body.email,
            user_name=body.name,
            password=body.password,
        )
    except EmailTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "An account with this email already exists"
        ) from None
    return SignupResponse(
        user_id=created.user_id,
        organization_id=created.org_id,
        organization_slug=created.slug,
    )


class LoginRequest(RequestBody):
    """Looser than signup on purpose: a wrong format is just a login that fails."""

    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, to_lower=True, max_length=320, pattern=r"^[^\x00-\x1f\x7f]+$"
        ),
    ]
    password: Annotated[SecretStr, Field(max_length=128)]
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


@router.post("/login")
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
    refresh_token: Annotated[SecretStr, Field(max_length=200)]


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
    )
