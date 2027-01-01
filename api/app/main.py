"""Builds the API. Run: uv run --directory api uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from app.auth.invites_router import router as invites_router
from app.auth.join_router import router as join_router
from app.auth.roles_router import router as roles_router
from app.auth.router import router as auth_router
from app.core.config import Settings
from app.core.dependencies import open_connections
from app.core.errors import invalid_request
from app.core.logging import configure_logging
from app.core.storage import open_storage
from app.documents.router import router as documents_router
from app.health.router import router as health_router
from app.projects.router import router as projects_router
from app.tenancy.router import router as members_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_connections(config) as (engine, redis), open_storage(config) as storage:
            app.state.engine = engine
            app.state.redis = redis
            app.state.storage = storage
            yield

    app = FastAPI(title="Enterprise AI Platform", lifespan=lifespan)
    app.state.settings = config
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(members_router)
    app.include_router(invites_router)
    app.include_router(roles_router)
    app.include_router(join_router)
    app.include_router(projects_router)
    app.include_router(documents_router)
    return app
