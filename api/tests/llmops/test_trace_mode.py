"""GET and PUT /settings/tracing, and the audit log behind them (needs `make up`)."""

import asyncio
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth.context import AuthContext
from app.llmops.trace_mode import change_trace_mode
from app.tenancy.current_org import set_current_org
from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import Tenants, query, run_as_app, run_sql

URL = "/settings/tracing"
FULL = {"trace_content_mode": "full"}


async def events(tenants: Tenants) -> list[str]:
    return await query(
        tenants.admin_url,
        "SELECT action || ' ' || (details->>'from' IS NULL) || ' ' || "
        "COALESCE(details->>'to', 'default') FROM audit_events ORDER BY created_at",
    )


async def test_without_a_choice_the_default_applies(
    client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await log_in_as("admin")
    response = await client.get(URL)
    assert response.json() == {"trace_content_mode": "metadata", "is_default": True}


async def test_an_admin_can_switch_and_it_is_audited(
    client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await log_in_as("admin")
    response = await client.put(URL, json=FULL)
    assert response.json() == {"trace_content_mode": "full", "is_default": False}
    assert (await client.put(URL, json=FULL)).status_code == 200  # no change, so no event
    response = await client.put(URL, json={"trace_content_mode": None})
    assert response.json() == {"trace_content_mode": "metadata", "is_default": True}

    assert await events(tenants) == [
        "trace_content_mode.changed true full",
        "trace_content_mode.changed false default",
    ]
    [org_id, _] = await query(tenants.admin_url, "SELECT org_id FROM audit_events")
    assert org_id == tenants.org_a
    who = (
        "SELECT r.name FROM audit_events e JOIN memberships m USING (user_id, org_id) "
        "JOIN roles r ON r.id = m.role_id"
    )
    assert await query(tenants.admin_url, who) == ["admin", "admin"]


async def test_the_other_organization_keeps_its_mode(
    client: AsyncClient, log_in_as: LogInAs, tenants: Tenants
) -> None:
    await log_in_as("admin")
    await client.put(URL, json=FULL)
    other = f"SELECT trace_content_mode FROM organizations WHERE id = '{tenants.org_b}'"  # noqa: S608
    assert await query(tenants.admin_url, other) == [None]


@pytest.mark.parametrize("role", ["engineer", "pm", "analyst", "viewer"])
async def test_others_cannot_switch(
    client: AsyncClient, log_in_as: LogInAs, tenants: Tenants, role: str
) -> None:
    await log_in_as(role)
    assert (await client.put(URL, json=FULL)).status_code == 403
    assert await events(tenants) == []
    modes = "SELECT count(trace_content_mode) FROM organizations"
    assert await query(tenants.admin_url, modes) == [0]


@pytest.mark.parametrize("body", [{}, {"trace_content_mode": "everything"}])
async def test_unknown_modes_are_refused(
    client: AsyncClient, log_in_as: LogInAs, body: dict[str, str]
) -> None:
    await log_in_as("admin")
    assert (await client.put(URL, json=body)).status_code == 422


async def test_without_its_audit_event_nothing_changes(
    client: AsyncClient, log_in_as: LogInAs, tenants: Tenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: object) -> None:
        raise RuntimeError

    monkeypatch.setattr("app.llmops.trace_mode.record_event", fail)
    await log_in_as("admin")
    assert (await client.put(URL, json=FULL)).status_code == 500
    modes = "SELECT count(trace_content_mode) FROM organizations"
    assert await query(tenants.admin_url, modes) == [0]


async def test_calls_are_recorded_while_a_change_is_open(tenants: Tenants) -> None:
    [user_id, *_] = await query(tenants.admin_url, "SELECT user_id FROM memberships")
    engine = create_async_engine(tenants.app_url)
    try:
        async with AsyncSession(engine) as session, session.begin():
            await set_current_org(session, tenants.org_a)
            auth = AuthContext(user_id=UUID(str(user_id)), org_id=tenants.org_a)
            await change_trace_mode(session, auth, None)  # only takes the lock
            async with asyncio.timeout(3), engine.begin() as connection:
                await set_current_org(connection, tenants.org_a)
                await connection.execute(text(add_event(tenants.org_a)))
    finally:
        await engine.dispose()


# --- The database itself ---


def add_event(org_id: object) -> str:
    return f"INSERT INTO audit_events (org_id, action, details) VALUES ('{org_id}', 'x', '{{}}')"  # noqa: S608


def test_audit_events_stay_in_the_organization(tenants: Tenants) -> None:
    run_sql(tenants.admin_url, add_event(tenants.org_a), add_event(tenants.org_b))
    owners = "SELECT org_id FROM audit_events"
    assert run_as_app(tenants.app_url, tenants.org_a, owners) == [tenants.org_a]
    assert run_as_app(tenants.app_url, None, owners) == []
    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(tenants.app_url, tenants.org_a, add_event(tenants.org_b))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_events SET action = 'y'",
        "DELETE FROM audit_events",
        "UPDATE organizations SET name = 'y'",
    ],
)
def test_history_and_other_columns_cannot_be_changed(tenants: Tenants, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(tenants.app_url, tenants.org_a, statement)


def test_a_change_without_where_reaches_only_the_own_organization(tenants: Tenants) -> None:
    change = "UPDATE organizations SET trace_content_mode = 'full' RETURNING id"
    assert run_as_app(tenants.app_url, tenants.org_a, change) == [tenants.org_a]
