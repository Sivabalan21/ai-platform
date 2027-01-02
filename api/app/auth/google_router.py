"""Routes for logging in with Google."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal, cast
from uuid import UUID

from authlib.integrations.starlette_client import StarletteOAuth2App
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from redis.asyncio import Redis

from app.auth.fields import AnyPassword, RequestBody, SecretToken
from app.auth.google import (
    AccountNotLinkedError,
    AlreadyLinkedError,
    EmailNotVerifiedError,
    GoogleLoginFailedError,
    GooglePerson,
    GoogleUnavailableError,
    InvalidGoogleInviteError,
    InvalidTicketError,
    accept_invite_with_google,
    create_ticket,
    find_linked_user,
    has_password_account,
    is_for_invite,
    link_account,
    read_answer,
    read_ticket,
    redirect_to_google,
    use_up_ticket,
)
from app.auth.login import (
    ChooseOrganizationError,
    InvalidLoginError,
    NotAMemberError,
    OrganizationChoice,
    start_login,
)
from app.auth.router import TokenResponse, token_response
from app.core.dependencies import EngineDep, RedisDep, SettingsDep
from app.limits.dependencies import LimitCaller

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/google", tags=["auth"], dependencies=[LimitCaller])

type NextStep = Literal["choose_organization", "enter_password", "accept_invite"]

MESSAGES: dict[NextStep, str] = {
    "choose_organization": "Choose an organization",
    # pragma: allowlist nextline secret
    "enter_password": "You already have an account. Enter its password once to link Google",
    "accept_invite": "Use the link from your invite to join an organization",
}


def get_google_client(request: Request) -> StarletteOAuth2App:
    client = request.app.state.google
    if client is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Google login is not set up")
    return cast(StarletteOAuth2App, client)


GoogleDep = Annotated[StarletteOAuth2App, Depends(get_google_client)]


@contextmanager
def google_errors() -> Iterator[None]:
    """Turn the errors of the Google functions into responses."""
    try:
        yield
    except GoogleLoginFailedError as error:
        logger.warning("google login failed: %s", error)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Google login did not work. Please start again"
        ) from None
    except GoogleUnavailableError as error:
        logger.warning("google is not available: %s", error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Google cannot be reached, try again later"
        ) from None
    except EmailNotVerifiedError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Verify your email address at Google first"
        ) from None
    except InvalidTicketError:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Please log in with Google again"
        ) from None
    except InvalidLoginError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect password") from None
    except AlreadyLinkedError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This account is linked to another Google account"
        ) from None
    except InvalidGoogleInviteError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This invite is not valid for your Google email. Ask for a new one",
        ) from None
    except NotAMemberError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Not a member of this organization"
        ) from None


def one_more_step(
    step: NextStep, ticket: str, organizations: list[OrganizationChoice] | None = None
) -> HTTPException:
    """The Google part worked. The ticket proves that in the next request."""
    detail: dict[str, object] = {"message": MESSAGES[step], "next": step, "ticket": ticket}
    if organizations is not None:
        detail["organizations"] = [
            {"id": str(organization.id), "name": organization.name}
            for organization in organizations
        ]
    return HTTPException(status.HTTP_409_CONFLICT, detail, headers={"Cache-Control": "no-store"})


@router.get("/login")
async def google_login(
    request: Request, google: GoogleDep, settings: SettingsDep, for_invite: bool = False
) -> RedirectResponse:
    """Open this in a browser. With for_invite, the login ends with a ticket for the invite."""
    with google_errors():
        return await redirect_to_google(
            google, request, settings.google_redirect_url, for_invite=for_invite
        )


@router.get("/callback")
async def google_callback(
    request: Request,
    google: GoogleDep,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    response: Response,
) -> TokenResponse:
    """Google sends the browser here. Answers with our tokens, or with 409 and the next step."""
    with google_errors():
        person = await read_answer(google, request)
        user_id = await find_linked_user(engine, person)
        if user_id is None and await has_password_account(engine, person):
            raise one_more_step("enter_password", await create_ticket(redis, person))
        if user_id is None or is_for_invite(request):
            raise one_more_step("accept_invite", await create_ticket(redis, person))
        try:
            tokens = await start_login(engine, settings.secret_key, user_id=user_id, org_id=None)
        except ChooseOrganizationError as choice:
            ticket = await create_ticket(redis, person)
            raise one_more_step("choose_organization", ticket, choice.organizations) from None
        except NotAMemberError:  # removed from their last organization, so only an invite helps
            ticket = await create_ticket(redis, person)
            raise one_more_step("accept_invite", ticket) from None
    return token_response(tokens, response)


class TicketRequest(RequestBody):
    ticket: SecretToken


async def read_request_ticket(redis: Redis, body: TicketRequest) -> GooglePerson:
    return await read_ticket(redis, body.ticket.get_secret_value())


class ChooseOrganizationRequest(TicketRequest):
    organization_id: UUID


@router.post("/choose-organization")
async def google_choose_organization(
    body: ChooseOrganizationRequest,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    response: Response,
) -> TokenResponse:
    """Finish the login of a person who belongs to several organizations."""
    with google_errors():
        user_id = await find_linked_user(engine, await read_request_ticket(redis, body))
        if user_id is None:
            raise InvalidTicketError
        tokens = await start_login(
            engine, settings.secret_key, user_id=user_id, org_id=body.organization_id
        )
        await use_up_ticket(redis, body.ticket.get_secret_value())
    return token_response(tokens, response)


class LinkRequest(TicketRequest):
    password: AnyPassword
    organization_id: UUID | None = None  # needed only by people in several organizations


@router.post("/link")
async def google_link(
    body: LinkRequest,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    response: Response,
) -> TokenResponse:
    """Link Google to the existing account and log in. Needed only once."""
    ticket = body.ticket.get_secret_value()
    with google_errors():
        person = await read_request_ticket(redis, body)
        user_id = await link_account(engine, person, body.password)
        try:
            tokens = await start_login(
                engine, settings.secret_key, user_id=user_id, org_id=body.organization_id
            )
        except ChooseOrganizationError as choice:
            # The link is saved, so the same ticket now works for choosing.
            raise one_more_step("choose_organization", ticket, choice.organizations) from None
        except NotAMemberError:
            if body.organization_id is not None:
                raise
            raise one_more_step("accept_invite", ticket) from None
        await use_up_ticket(redis, ticket)
    return token_response(tokens, response)


class AcceptGoogleInviteRequest(TicketRequest):
    invite_token: SecretToken


@router.post("/accept-invite")
async def google_accept_invite(
    body: AcceptGoogleInviteRequest,
    engine: EngineDep,
    redis: RedisDep,
    settings: SettingsDep,
    response: Response,
) -> TokenResponse:
    """Join the organization and log in to it. A new account gets no password."""
    ticket = body.ticket.get_secret_value()
    with google_errors():
        person = await read_request_ticket(redis, body)
        try:
            user_id, org_id = await accept_invite_with_google(
                engine, person, body.invite_token.get_secret_value()
            )
        except AccountNotLinkedError:
            raise one_more_step("enter_password", ticket) from None
        tokens = await start_login(engine, settings.secret_key, user_id=user_id, org_id=org_id)
        await use_up_ticket(redis, ticket)
    return token_response(tokens, response)
