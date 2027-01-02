"""Routes for asking to join an organization."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.auth.accounts import NewAccountDetailsError, WrongPasswordError
from app.auth.context import AuthDep
from app.auth.fields import MIN_PASSWORD_LENGTH, AnyPassword, Email, Name, RequestBody, SecretToken
from app.auth.invites import AlreadyMemberError
from app.auth.join_links import get_join_link, remove_join_link, reset_join_link
from app.auth.join_requests import (
    AlreadyRequestedError,
    EmailNotConfirmedError,
    EmailTakenError,
    InvalidConfirmLinkError,
    InvalidJoinLinkError,
    RequestNotOpenError,
    TooManyRequestsError,
    approve_request,
    ask_to_join,
    confirm_join_email,
    list_open_requests,
    reject_request,
    withdraw_request,
)
from app.auth.permissions import require_permission
from app.auth.roles import RoleTooPowerfulError, UnknownRoleError
from app.core.dependencies import EngineDep, RedisDep, SettingsDep
from app.email import messages
from app.email.limits import limit_emails
from app.email.mailer import MailerDep, send_or_refuse
from app.limits.dependencies import LimitCaller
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
    confirm_email: bool  # true when we sent a link that has to be opened first


@router.post(
    "/auth/join-requests",
    status_code=status.HTTP_202_ACCEPTED,
    tags=["auth"],
    dependencies=[LimitCaller],
)
async def ask(
    body: AskToJoinRequest,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> AskToJoinResponse:
    """Ask to join. The person can log in to the organization only after somebody approves.

    Somebody without an account must also confirm their email.
    """
    try:
        sent = await ask_to_join(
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
            status.HTTP_409_CONFLICT,
            "There is already an open request for this email. If you did not get our email, try "
            "again in a few minutes",
        ) from None
    except TooManyRequestsError:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many open requests. Try again later"
        ) from None
    if sent.token is not None:
        message = messages.confirm_join_request(settings.public_url, sent.token)
        try:
            await limit_emails(redis, settings, body.email, org_id=sent.org_id)
            await send_or_refuse(mailer, body.email, message)
        except HTTPException:
            await withdraw_request(engine, sent)
            raise
    return AskToJoinResponse(organization=sent.organization, confirm_email=sent.token is not None)


class ConfirmJoinRequest(RequestBody):
    token: SecretToken
    password: AnyPassword  # the one chosen when asking


class ConfirmJoinResponse(BaseModel):
    organization: str


@router.post("/auth/confirm-join", tags=["auth"], dependencies=[LimitCaller])
async def confirm(body: ConfirmJoinRequest, engine: EngineDep) -> ConfirmJoinResponse:
    """Confirm the email of a request to join. Somebody still has to approve the request."""
    try:
        organization = await confirm_join_email(
            engine, token=body.token.get_secret_value(), password=body.password
        )
    except InvalidConfirmLinkError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This link is not valid any more. If you have not used it yet, ask to join again",
        ) from None
    except WrongPasswordError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This is not the password you chose when asking"
        ) from None
    return ConfirmJoinResponse(organization=organization)


class OpenRequestResponse(BaseModel):
    id: UUID
    email: str
    email_verified: bool  # until then it can be somebody else's address, and nobody can approve
    name: str
    has_account: bool
    created_at: datetime
    expires_at: datetime


@router.get("/join-requests", dependencies=[require_permission("members:invite")], tags=["members"])
async def get_requests(
    session: TenantSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[OpenRequestResponse]:
    """Requests that wait for an answer, oldest first."""
    requests = await list_open_requests(session, limit=limit, offset=offset)
    return [OpenRequestResponse(**vars(request)) for request in requests]


class ApproveRequest(RequestBody):
    role: Name


class ApproveResponse(BaseModel):
    email: str
    role: str


@router.post(
    "/join-requests/{request_id}/approve",
    dependencies=[require_permission("members:invite")],
    tags=["members"],
)
async def approve(
    request_id: UUID, body: ApproveRequest, auth: AuthDep, session: TenantSession
) -> ApproveResponse:
    """Let the person in with this role. They can log in right away."""
    try:
        email = await approve_request(session, auth, request_id, body.role)
    except UnknownRoleError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "There is no role with this name"
        ) from None
    except RoleTooPowerfulError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This role, or an open invite for this person, can do more than your own",
        ) from None
    except RequestNotOpenError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No open request with this id") from None
    except EmailNotConfirmedError:
        # Otherwise somebody could type a colleague's email and be let in under their name.
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This person has not confirmed their email yet"
        ) from None
    except AlreadyMemberError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This person is already a member") from None
    except EmailTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This email already has an account. Invite the person if they log in with Google. "
            "Otherwise reject this request, and they can ask again",
        ) from None
    return ApproveResponse(email=email, role=body.role)


@router.post(
    "/join-requests/{request_id}/reject",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("members:invite")],
    tags=["members"],
)
async def reject(request_id: UUID, auth: AuthDep, session: TenantSession) -> None:
    """Refuse the request and delete its password hash."""
    try:
        await reject_request(session, auth, request_id)
    except RequestNotOpenError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No open request with this id") from None
