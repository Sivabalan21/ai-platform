"""Keeps emails in memory, so that tests can read the secret links in them."""

from dataclasses import dataclass, field

from httpx import ASGITransport, AsyncClient

from app.email.mailer import EmailError
from app.email.messages import Message


@dataclass
class FakeMailer:
    sent: list[tuple[str, Message]] = field(default_factory=list)
    broken: bool = False

    async def send(self, to: str, message: Message) -> None:
        if self.broken:
            raise EmailError("ClientError MessageRejected")
        self.sent.append((to, message))

    def newest_token(self, to: str, page: str) -> str:
        """The secret from the newest email to this address, which must link to this page."""
        message = [message for address, message in self.sent if address == to][-1]
        assert message.link in message.text.splitlines()
        address, _, token = message.link.partition("#")
        assert address == f"http://localhost:3001{page}"
        return token


def mailer_of(client: AsyncClient) -> FakeMailer:
    """The mailer of the app that this client talks to."""
    transport = client._transport
    assert isinstance(transport, ASGITransport)
    mailer = transport.app.state.mailer  # type: ignore[attr-defined]
    assert isinstance(mailer, FakeMailer)
    return mailer
