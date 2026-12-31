from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
async def app(app_url: str, settings: Settings) -> AsyncIterator[FastAPI]:
    """The real app, connected as app_user to a temporary database."""
    app = create_app(settings.model_copy(update={"database_url": SecretStr(app_url)}))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # Return a 500 response like a real server, instead of raising the error in the test.
    transport = ASGITransport(app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
