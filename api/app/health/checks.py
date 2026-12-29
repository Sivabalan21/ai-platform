"""One small check per dependency. Each returns None when healthy and raises when not."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends
from sqlalchemy import text

from app.core.dependencies import EngineDep, RedisDep

TIMEOUT_SECONDS = 1.0  # per check, so /health answers within about 2 seconds

Ping = Callable[[], Awaitable[None]]


def get_postgres_ping(engine: EngineDep) -> Ping:
    async def ping() -> None:
        async with asyncio.timeout(TIMEOUT_SECONDS), engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return ping


def get_redis_ping(redis: RedisDep) -> Ping:
    async def ping() -> None:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            await redis.ping()

    return ping


PostgresPing = Annotated[Ping, Depends(get_postgres_ping)]
RedisPing = Annotated[Ping, Depends(get_redis_ping)]
