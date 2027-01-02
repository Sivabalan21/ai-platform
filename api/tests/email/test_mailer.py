"""Choosing a mailer, and sending through a fake SES. No test sends a real email."""

import logging
from typing import Any, cast

import pytest
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.email.mailer import EmailError, LogMailer, SesMailer, open_mailer
from app.email.messages import Message

LINK = "https://app.example.test/invite#secret"
MESSAGE = Message("Hello", f"Open\n{LINK}\nsoon", LINK)
SENDER = "noreply@example.test"


class FakeSes:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.requests: list[dict[str, Any]] = []

    async def send_email(self, **request: Any) -> None:
        if self.error:
            raise self.error
        self.requests.append(request)


@pytest.mark.parametrize(
    ("app_env", "sender", "expected"),
    [
        ("local", "", LogMailer),
        ("production", "", type(None)),  # never the log: it would contain secret links
        ("production", SENDER, SesMailer),
        ("local", SENDER, SesMailer),
    ],
)
async def test_mailer_depends_on_the_settings(
    settings: Settings, app_env: str, sender: str, expected: type
) -> None:
    changes = {"app_env": app_env, "email_from": sender}

    async with open_mailer(settings.model_copy(update=changes)) as mailer:
        assert isinstance(mailer, expected)


async def test_ses_gets_the_whole_email() -> None:
    ses = FakeSes()

    await SesMailer(cast(Any, ses), SENDER).send("nina@example.com", MESSAGE)

    [request] = ses.requests
    assert request["FromEmailAddress"] == SENDER
    assert request["Destination"] == {"ToAddresses": ["nina@example.com"]}
    content = request["Content"]["Simple"]
    assert content["Subject"]["Data"] == MESSAGE.subject
    assert content["Body"]["Text"]["Data"] == MESSAGE.text


async def test_ses_errors_do_not_name_the_person(caplog: pytest.LogCaptureFixture) -> None:
    """In the SES sandbox, the error text contains the address that is not verified."""
    details = {"Code": "MessageRejected", "Message": "not verified: nina@example.com"}
    ses = FakeSes(ClientError(cast(Any, {"Error": details}), "SendEmail"))

    with caplog.at_level(logging.DEBUG), pytest.raises(EmailError) as caught:
        await SesMailer(cast(Any, ses), SENDER).send("nina@example.com", MESSAGE)

    assert str(caught.value) == "ClientError MessageRejected"
    assert caught.value.__suppress_context__
    assert "nina" not in caplog.text


async def test_log_shows_a_link_that_can_be_copied(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        await LogMailer().send("nina@example.com", MESSAGE)

    assert caplog.records[-1].getMessage().endswith(f" {LINK}")
