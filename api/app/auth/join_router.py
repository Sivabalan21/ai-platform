"""Routes for asking to join an organization."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.auth.accounts import NewAccountDetailsError, WrongPasswordError
from app.auth.context import AuthDep
from app.auth.fields import MIN_PASSWORD_LENGTH, AnyPassword, Email, Name, RequestBody, SecretToken
from app.auth.invites import AlreadyMemberError
from app.auth.join_links import get_join_link, remove_join_link, reset_join_link
from app.auth.join_requests import (
    AlreadyRequestedError,
    InvalidJoinLinkError,
    TooManyRequestsError,
    ask_to_join,
)
from app.auth.permissions import require_permission
from app.core.dependencies import EngineDep
from app.tenancy.dependencies import TenantSession

router = APIRouter()


class JoinLinkResponse(BaseModel):
    """Without a token, the link is switched off."""

    token: str | None = None
    created_at: datetime | None = None


@router.get("/join-link", dependencies=[require_permission("members:manage")], tags=["members"])
async def read_join_link(session: TenantSession) -> JoinLinkResponse:
    link = await get_join_link(session)
    if link is None:
        return JoinLinkResponse()
    return JoinLinkResponse(token=link.token, created_at=link.created_at)


@router.post("/join-link", dependencies=[require_permission("members:manage")], tags=["members"])
async def create_join_link(auth: AuthDep, session: TenantSession) -> JoinLinkResponse:
    """Switch the link on. If it is on already, replace it, and the old one stops working."""
    link = await reset_join_link(session, auth.org_id)
    return JoinLinkResponse(token=link.token, created_at=link.created_at)


@router.delete(
    "/join-link",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("members:manage")],
    tags=["members"],
)
async def delete_join_link(session: TenantSession) -> None:
    """Switch the link off. Doing it twice is not an error."""
    await remove_join_link(session)


class AskToJoinRequest(RequestBody):
    token: SecretToken
    email: Email
    name: Name
    password: AnyPassword  # a new one, or the current one of an existing account


class AskToJoinResponse(BaseModel):
    organization: str


@router.post("/auth/join-requests", status_code=status.HTTP_202_ACCEPTED, tags=["auth"])
async def ask(body: AskToJoinRequest, engine: EngineDep) -> AskToJoinResponse:
    """Ask to join. The person can log in to the organization only after somebody approves."""
    try:
        organization = await ask_to_join(
            engine,
            token=body.token.get_secret_value(),
            email=body.email,
            name=body.name,
            password=body.password,
        )
    except InvalidJoinLinkError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "This link is not valid. Ask for a new one"
        ) from None
    except WrongPasswordError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "You already have an account. Enter its password"
        ) from None
    except NewAccountDetailsError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Enter a password of at least {MIN_PASSWORD_LENGTH} characters",
        ) from None
    except AlreadyMemberError:
        raise HTTPException(status.HTTP_409_CONFLICT, "You are already a member") from None
    except AlreadyRequestedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "There is already an open request for this email"
        ) from None
    except TooManyRequestsError:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many open requests. Try again later"
        ) from None
    return AskToJoinResponse(organization=organization)
