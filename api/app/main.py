"""Builds the API. Run: uv run --directory api uvicorn app.main:create_app --factory"""

import hashlib
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.middleware.sessions import SessionMiddleware

from app.auth.google import STEP_LIFETIME, create_google_client
from app.auth.google_router import router as google_router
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
from app.email.mailer import open_mailer
from app.gateway.router import router as gateway_router
from app.gateway.service import open_gateway
from app.gateway.usage_router import router as usage_router
from app.health.router import router as health_router
from app.llmops.router import router as tracing_settings_router
from app.projects.router import router as projects_router
from app.tenancy.router import router as members_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with (
            open_connections(config) as (engine, redis),
            open_storage(config) as storage,
            open_gateway(config, engine, redis) as gateway,
            open_mailer(config) as mailer,
        ):
            app.state.engine = engine
            app.state.redis = redis
            app.state.storage = storage
            app.state.gateway = gateway
            app.state.mailer = mailer
            app.state.google = create_google_client(config, redis)
            yield

    app = FastAPI(title="Enterprise AI Platform", lifespan=lifespan)
    app.state.settings = config
    # Only for the minutes between leaving for Google and coming back. Our logins use tokens.
    app.add_middleware(
        SessionMiddleware,
        # A key of its own, so that a signed cookie can never be mistaken for an access token.
        secret_key=hmac.new(
            config.secret_key.get_secret_value().encode(), b"google login cookie", hashlib.sha256
        ).hexdigest(),
        session_cookie="google_login",
        path="/auth/google",
        max_age=int(STEP_LIFETIME.total_seconds()),
        same_site="lax",  # "strict" would not send it when Google redirects back
        https_only=config.app_env != "local",
    )
    app.add_exception_handler(RequestValidationError, invalid_request)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(google_router)
    app.include_router(members_router)
    app.include_router(invites_router)
    app.include_router(roles_router)
    app.include_router(join_router)
    app.include_router(projects_router)
    app.include_router(documents_router)
    app.include_router(gateway_router)
    app.include_router(usage_router)
    app.include_router(tracing_settings_router)
    return app
