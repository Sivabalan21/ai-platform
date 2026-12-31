"""These use the real services from the Docker stack (`make up`)."""

import asyncio

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.dependencies import open_connections
from app.health import checks
from app.health.checks import get_postgres_ping, get_redis_ping

CLOSED_PORT = "localhost:1"


async def test_pings_succeed_when_services_are_up(settings: Settings) -> None:
    async with open_connections(settings) as (engine, redis):
        await get_postgres_ping(engine)()
        await get_redis_ping(redis)()


async def test_pings_raise_when_services_are_down(settings: Settings) -> None:
    unreachable = settings.model_copy(
        update={
            "database_url": SecretStr(f"postgresql+asyncpg://nobody@{CLOSED_PORT}/none"),
            "redis_url": SecretStr(f"redis://{CLOSED_PORT}/0"),
        }
    )
    async with open_connections(unreachable) as (engine, redis):
        with pytest.raises(OSError):
            await get_postgres_ping(engine)()
        with pytest.raises(Exception, match="connect"):
            await get_redis_ping(redis)()


async def test_pings_give_up_on_a_service_that_never_replies(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    async def never_reply(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()  # returns only when the client hangs up
        writer.close()

    monkeypatch.setattr(checks, "TIMEOUT_SECONDS", 0.1)
    async with await asyncio.start_server(never_reply, "127.0.0.1", 0) as server:
        address = f"127.0.0.1:{server.sockets[0].getsockname()[1]}"
        silent = settings.model_copy(
            update={
                "database_url": SecretStr(f"postgresql+asyncpg://nobody@{address}/none"),
                "redis_url": SecretStr(f"redis://{address}/0"),
            }
        )
        async with asyncio.timeout(5), open_connections(silent) as (engine, redis):
            with pytest.raises(TimeoutError):
                await get_postgres_ping(engine)()
            with pytest.raises(TimeoutError):
                await get_redis_ping(redis)()
