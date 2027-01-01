from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest
from httpx import AsyncClient

from app.auth.tokens import create_access_token
from app.core.config import Settings
from tests.auth.conftest import app, client  # noqa: F401  (fixtures used by these tests)
from tests.tenancy.helpers import Tenants, query

type LogIn = Callable[..., Awaitable[str]]


@pytest.fixture
def log_in(tenants: Tenants, client: AsyncClient, settings: Settings) -> LogIn:  # noqa: F811
    """Make the client send a token for this person, and return their user id."""

    async def send_token_for(name: str, org_id: UUID = tenants.org_a) -> str:
        [user_id] = await query(tenants.admin_url, f"SELECT id FROM users WHERE name = '{name}'")  # noqa: S608
        token = create_access_token(settings.secret_key, user_id=UUID(str(user_id)), org_id=org_id)
        client.headers["Authorization"] = f"Bearer {token}"
        return str(user_id)

    return send_token_for
