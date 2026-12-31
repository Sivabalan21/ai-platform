"""Routes for accounts and login."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import AfterValidator, BaseModel, EmailStr, Field, SecretStr, StringConstraints

from app.auth.signup import EmailTakenError, sign_up
from app.core.dependencies import EngineDep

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


class SignupRequest(BaseModel):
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
