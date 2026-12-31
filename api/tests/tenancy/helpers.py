"""Runs SQL from tests, either as admin or the way the API does."""

import asyncio
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

ORG_A = UUID("aaaaaaaa-0000-0000-0000-000000000000")
ORG_B = UUID("bbbbbbbb-0000-0000-0000-000000000000")

# For tests about something else that need to demote or remove every member.
ALLOW_NO_ADMIN = "ALTER TABLE memberships DISABLE TRIGGER keep_an_admin"


@dataclass(frozen=True)
class Tenants:
    """The two sample companies in a temporary database."""

    admin_url: str
    app_url: str
    org_a: UUID
    org_b: UUID


def run_sql(url: str, *statements: str) -> list[str]:
    """Run each statement as admin and return the first column of the last one."""

    async def run() -> list[str]:
        engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
        async with engine.connect() as connection:
            for statement in statements:
                result = await connection.execute(text(statement))
            return list(result.scalars()) if result.returns_rows else []

    return asyncio.run(run())


def run_as_app(url: str, org_id: UUID | None, statement: str) -> list[str]:
    """Run one statement as app_user, in a transaction that sets the tenant unless it is None."""

    async def run() -> list[str]:
        engine = create_async_engine(url, poolclass=NullPool)
        async with engine.begin() as connection:
            if org_id is not None:
                await connection.execute(
                    text("SELECT set_config('app.current_org', :org, true)"), {"org": str(org_id)}
                )
            result = await connection.execute(text(statement))
            return list(result.scalars()) if result.returns_rows else []

    return asyncio.run(run())


async def query(url: str, *statements: str) -> list[str]:
    """run_sql starts its own event loop, so an async test must call it from a thread."""
    return await asyncio.to_thread(run_sql, url, *statements)


async def wait_until_blocked(admin_url: str) -> None:
    """Return once another connection to this database is waiting for a lock.

    Requests that are only sent together may still run one after the other. This proves an overlap.
    """
    waiting = (
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    async with asyncio.timeout(10):
        while await query(admin_url, waiting) == [0]:  # noqa: ASYNC110  (only Postgres knows)
            await asyncio.sleep(0.02)
