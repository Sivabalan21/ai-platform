from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.auth.tokens import create_access_token
from app.core.config import Settings
from app.main import create_app
from tests.auth.fake_mailer import FakeMailer
from tests.tenancy.helpers import Tenants, query

type LogInAs = Callable[[str], Awaitable[None]]


@pytest.fixture
async def app(app_url: str, settings: Settings) -> AsyncIterator[FastAPI]:
    """The real app, connected as app_user to a temporary database."""
    app = create_app(
        settings.model_copy(update={"database_url": SecretStr(app_url), "app_env": "local"})
    )
    async with app.router.lifespan_context(app):
        app.state.mailer = FakeMailer()
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # Return a 500 response like a real server, instead of raising the error in the test.
    transport = ASGITransport(app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
def log_in_as(tenants: Tenants, client: AsyncClient, settings: Settings) -> LogInAs:
    """Make the client send a token for somebody with this role in acme-a."""

    async def send_token_for(role: str) -> None:
        [user_id, *_] = await query(
            tenants.admin_url,
            "SELECT m.user_id FROM memberships m JOIN roles r ON r.id = m.role_id "  # noqa: S608
            f"WHERE m.org_id = '{tenants.org_a}' AND r.name = '{role}'",
        )
        token = create_access_token(
            settings.secret_key, user_id=UUID(str(user_id)), org_id=tenants.org_a
        )
        client.headers["Authorization"] = f"Bearer {token}"

    return send_token_for


@pytest.fixture
async def link(client: AsyncClient, log_in_as: LogInAs) -> str:
    """The join link of acme-a. The client stays logged in as its admin."""
    await log_in_as("admin")
    return str((await client.post("/join-link")).json()["token"])
