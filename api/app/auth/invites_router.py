"""Routes for inviting people and accepting an invite."""

import logging
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.auth.accounts import NewAccountDetailsError, WrongPasswordError
from app.auth.context import AuthDep, not_authenticated
from app.auth.fields import MIN_PASSWORD_LENGTH, AnyPassword, Email, Name, RequestBody, SecretToken
from app.auth.invites import (
    AlreadyMemberError,
    InvalidInviteError,
    InviteNotFoundError,
    InviterRemovedError,
    accept_invite,
    cancel_invite,
    create_invite,
    list_open_invites,
)
from app.auth.permissions import require_permission
from app.auth.roles import RoleTooPowerfulError, UnknownRoleError
from app.core.dependencies import EngineDep, SettingsDep
from app.limits.dependencies import LimitCaller
from app.tenancy.dependencies import TenantSession

logger = logging.getLogger(__name__)
router = APIRouter()


class InviteRequest(RequestBody):
    email: Email
    role: Name


class InviteResponse(BaseModel):
    id: UUID
    email: str
    role: str
    expires_at: datetime


@router.post(
    "/invites",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_permission("members:invite")],
    tags=["members"],
)
async def invite(
    body: InviteRequest, auth: AuthDep, session: TenantSession, settings: SettingsDep
) -> InviteResponse:
    """Invite somebody by email. Inviting the same email again replaces the earlier invite."""
    if settings.app_env != "local":
        # Better than storing an invite that nobody will ever receive.
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Email sending is not set up")
    try:
        created = await create_invite(session, auth, email=body.email, role_name=body.role)
    except UnknownRoleError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "There is no role with this name"
        ) from None
    except RoleTooPowerfulError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This role can do more than your own"
        ) from None
    except InviterRemovedError:
        raise not_authenticated() from None
    except AlreadyMemberError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This person is already a member") from None

    # The secret goes to the invited person, never to the admin who called this route. Until
    # emails exist, a developer copies it from the log. The check above keeps this local.
    logger.info("invite for %s, token for POST /auth/accept-invite: %s", body.email, created.token)
    return InviteResponse(
        id=created.id, email=body.email, role=body.role, expires_at=created.expires_at
    )


class OpenInviteResponse(BaseModel):
    id: UUID
    email: str
    role: str
    invited_by: str
    created_at: datetime
    expires_at: datetime


@router.get("/invites", dependencies=[require_permission("members:invite")], tags=["members"])
async def get_invites(
    session: TenantSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[OpenInviteResponse]:
    """Invites that nobody has accepted yet, newest first. The secrets cannot be read back."""
    invites = await list_open_invites(session, limit=limit, offset=offset)
    return [OpenInviteResponse(**vars(invite)) for invite in invites]


@router.delete(
    "/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("members:invite")],
    tags=["members"],
)
async def delete_invite(invite_id: UUID, auth: AuthDep, session: TenantSession) -> None:
    """Cancel an open invite. Its link stops working."""
    try:
        await cancel_invite(session, auth, invite_id)
    except InviteNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found") from None
    except RoleTooPowerfulError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "The role of this invite can do more than your own"
        ) from None


class AcceptInviteRequest(RequestBody):
    token: SecretToken
    password: AnyPassword  # a new one, or the current one of an existing account
    name: Name | None = None  # needed only for a new account


class AcceptInviteResponse(BaseModel):
    organization_id: UUID


@router.post("/auth/accept-invite", tags=["auth"], dependencies=[LimitCaller])
async def accept(body: AcceptInviteRequest, engine: EngineDep) -> AcceptInviteResponse:
    """Join the organization. After this the person can log in to it."""
    try:
        org_id = await accept_invite(
            engine, token=body.token.get_secret_value(), password=body.password, name=body.name
        )
    except InvalidInviteError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This invite is not valid. If you log in with Google, accept it that way. "
            "Otherwise ask for a new one",
        ) from None
    except WrongPasswordError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "You already have an account. Enter its password"
        ) from None
    except NewAccountDetailsError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Enter your name and a password of at least {MIN_PASSWORD_LENGTH} characters",
        ) from None
    return AcceptInviteResponse(organization_id=org_id)
