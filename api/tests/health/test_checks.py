"""These use the real services from the Docker stack (`make up`)."""

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.dependencies import open_connections
from app.health.checks import get_postgres_ping, get_redis_ping

CLOSED_PORT = "localhost:1"


async def test_pings_succeed_when_services_are_up(settings: Settings) -> None:
    async with open_connections(settings) as (engine, redis):
        await get_postgres_ping(engine)()
        await get_redis_ping(redis)()


async def test_pings_raise_when_services_are_down() -> None:
    settings = Settings(
        database_url=SecretStr(f"postgresql+asyncpg://nobody@{CLOSED_PORT}/none"),
        redis_url=SecretStr(f"redis://{CLOSED_PORT}/0"),
    )
    async with open_connections(settings) as (engine, redis):
        with pytest.raises(OSError):
            await get_postgres_ping(engine)()
        with pytest.raises(Exception, match="connect"):
            await get_redis_ping(redis)()
