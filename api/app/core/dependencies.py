"""Connections shared by all requests, supplied to handlers through Depends."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, cast

from fastapi import Depends, Request
from redis.asyncio import BlockingConnectionPool, Redis
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings

REDIS_CONNECTIONS = 50
REDIS_WAIT = 1  # seconds for a free connection


def create_redis(settings: Settings) -> Redis:
    """Requests wait for a free connection. The default pool raises an error instead, so a flood
    of logins would get past the rate limit, which lets requests through when Redis fails."""
    return Redis.from_pool(
        BlockingConnectionPool.from_url(
            settings.redis_url.get_secret_value(),
            max_connections=REDIS_CONNECTIONS,
            timeout=REDIS_WAIT,
        )
    )


@asynccontextmanager
async def open_connections(settings: Settings) -> AsyncIterator[tuple[AsyncEngine, Redis]]:
    """Create the connection pools and always close them. Nothing connects until first use."""
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        pool_pre_ping=True,
        hide_parameters=True,  # query errors reach the logs, and values can be personal or secret
    )
    redis = create_redis(settings)
    try:
        yield engine, redis
    finally:
        await redis.aclose()
        await engine.dispose()


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def get_redis(request: Request) -> Redis:
    return cast(Redis, request.app.state.redis)


SettingsDep = Annotated[Settings, Depends(get_settings)]
EngineDep = Annotated[AsyncEngine, Depends(get_engine)]
RedisDep = Annotated[Redis, Depends(get_redis)]
