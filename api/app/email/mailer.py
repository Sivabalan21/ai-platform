"""Sends emails: with Amazon SES, or to the log during local development."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated, Protocol, cast

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings
from app.core.storage import failure_reason
from app.email.messages import Message

if TYPE_CHECKING:  # this package is installed only for development
    from types_aiobotocore_sesv2 import SESV2Client

logger = logging.getLogger(__name__)


class EmailError(Exception):
    """The email was not accepted for sending. Its text is safe to log."""


class Mailer(Protocol):
    async def send(self, to: str, message: Message) -> None:
        """Hand the email over, or raise EmailError. This does not prove that it arrives."""


class LogMailer:
    """Writes emails to the log, secret links included, so it is only for local development."""

    async def send(self, to: str, message: Message) -> None:
        logger.info("email to %s: %s\n%s", to, message.subject, message.text)
        # Again on its own, because the JSON log writes line breaks as text next to the link.
        logger.info("link in this email: %s", message.link)


class SesMailer:
    def __init__(self, client: "SESV2Client", sender: str) -> None:
        self._client = client
        self._sender = sender

    async def send(self, to: str, message: Message) -> None:
        try:
            await self._client.send_email(
                FromEmailAddress=self._sender,
                Destination={"ToAddresses": [to]},
                Content={
                    "Simple": {
                        "Subject": {"Data": message.subject, "Charset": "UTF-8"},
                        "Body": {"Text": {"Data": message.text, "Charset": "UTF-8"}},
                    }
                },
            )
        except (BotoCoreError, ClientError) as error:
            # Without "from error": the original text can contain the address.
            raise EmailError(failure_reason(error)) from None


@asynccontextmanager
async def open_mailer(settings: Settings) -> AsyncIterator[Mailer | None]:
    """Yield None when emails are not set up. Nothing connects until the first email."""
    if not settings.email_from:
        yield LogMailer() if settings.app_env == "local" else None
        return
    # No keys here: on the server they come from the role of the machine.
    async with get_session().create_client(
        "sesv2",
        region_name=settings.ses_region,
        config=AioConfig(
            connect_timeout=3,
            read_timeout=5,
            retries={"total_max_attempts": 2, "mode": "standard"},
        ),
    ) as client:
        yield SesMailer(client, settings.email_from)


def get_mailer(request: Request) -> Mailer:
    """Refuse before anything is stored, or people would wait for an email that never comes."""
    mailer = cast(Mailer | None, request.app.state.mailer)
    if mailer is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Email sending is not set up")
    return mailer


async def send_or_refuse(
    mailer: Mailer,
    to: str,
    message: Message,
    problem: str = "The email could not be sent. Try again later",
) -> None:
    """Send, or answer 503."""
    try:
        await mailer.send(to, message)
    except EmailError as error:
        logger.error("an email could not be sent: %s", error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, problem) from None


MailerDep = Annotated[Mailer, Depends(get_mailer)]
