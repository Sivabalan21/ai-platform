"""Sends real requests through the tenant session to a real database (needs `make up`)."""

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import InvalidRequestError

from app.auth.context import AuthContext, get_auth_context
from app.core.config import Settings
from app.main import create_app
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, Organization
from tests.tenancy.helpers import ORG_A, ORG_B, run_sql

READ_TENANT = "SELECT current_setting('app.current_org', true)"
READ_CONNECTION_ID = "SELECT pg_backend_pid()"


@pytest.fixture
async def app(app_url: str, two_orgs: None, settings: Settings) -> AsyncIterator[FastAPI]:
    """The real app on the temporary database, plus a few routes that exist only for these tests."""
    app = create_app(settings.model_copy(update={"database_url": SecretStr(app_url)}))

    @app.get("/orgs")
    async def list_orgs(session: TenantSession) -> dict[str, object]:
        slugs = await session.scalars(select(Organization.slug))  # no WHERE
        return {"slugs": slugs.all(), "connection": await session.scalar(text(READ_CONNECTION_ID))}

    @app.delete("/members")
    async def delete_members(session: TenantSession, fail: bool = False) -> None:
        for member in await session.scalars(select(Membership)):
            await session.delete(member)
        await session.flush()
        if fail:
            raise HTTPException(409)

    @app.patch("/members")
    async def set_unknown_user(session: TenantSession) -> None:
        for member in await session.scalars(select(Membership)):
            member.user_id = uuid4()
        await session.flush()

    @app.get("/keep-session")
    async def keep_session(session: TenantSession) -> None:
        app.state.kept_session = session

    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # Return a 500 response like a real server, instead of raising the error in the test.
    transport = ASGITransport(app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def log_in(app: FastAPI, org_id: UUID) -> None:
    caller = AuthContext(user_id=uuid4(), org_id=org_id)
    app.dependency_overrides[get_auth_context] = lambda: caller


async def test_caller_without_login_is_rejected(client: AsyncClient) -> None:
    response = await client.get("/orgs", headers={"X-Org-Id": str(ORG_A)})

    assert response.status_code == 401


async def test_tenant_does_not_carry_over_on_a_reused_connection(
    app: FastAPI, client: AsyncClient
) -> None:
    log_in(app, ORG_A)
    first = (await client.get("/orgs")).json()
    async with app.state.engine.connect() as connection:
        between = await connection.scalar(text(READ_TENANT))
    log_in(app, ORG_B)
    second = (await client.get("/orgs")).json()

    assert first["connection"] == second["connection"]  # otherwise this test proves nothing
    assert first["slugs"] == ["a"]
    assert between == ""
    assert second["slugs"] == ["b"]


@pytest.mark.usefixtures("membership_writes")
@pytest.mark.parametrize(("fail", "status", "members_left"), [(False, 200, 0), (True, 409, 1)])
async def test_commits_on_success_and_rolls_back_on_error(
    app: FastAPI, client: AsyncClient, fail: bool, status: int, members_left: int
) -> None:
    log_in(app, ORG_A)

    response = await client.delete("/members", params={"fail": fail})

    assert response.status_code == status
    async with app.state.engine.begin() as connection:
        await connection.execute(
            text("SELECT set_config('app.current_org', :org, true)"), {"org": str(ORG_A)}
        )
        assert await connection.scalar(text("SELECT count(*) FROM memberships")) == members_left


@pytest.fixture
def user_checked_at_commit(migrated_database: str) -> None:
    """Delay one check until commit, so that the commit itself can fail."""
    run_sql(
        migrated_database,
        "ALTER TABLE memberships ALTER CONSTRAINT fk_memberships_user_id_users "
        "DEFERRABLE INITIALLY DEFERRED",
    )


@pytest.mark.usefixtures("membership_writes", "user_checked_at_commit")
async def test_failed_commit_is_not_reported_as_success(app: FastAPI, client: AsyncClient) -> None:
    log_in(app, ORG_A)

    response = await client.patch("/members")

    assert response.status_code == 500


async def test_session_cannot_be_used_after_the_request(app: FastAPI, client: AsyncClient) -> None:
    log_in(app, ORG_A)
    assert (await client.get("/keep-session")).status_code == 200

    with pytest.raises(InvalidRequestError, match="closed"):
        await app.state.kept_session.scalars(select(Organization.slug))
