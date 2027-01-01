"""Alembic runs this file for every command. It connects as the admin role, never as app_user."""

import asyncio
import logging

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.audit import models as audit_models  # noqa: F401  (importing registers the tables)
from app.auth import models as auth_models  # noqa: F401  (importing registers the tables)
from app.core.config import AdminSettings
from app.core.database import Base
from app.documents import models as document_models  # noqa: F401  (importing registers the tables)
from app.gateway import models as gateway_models  # noqa: F401  (importing registers the tables)
from app.projects import models as project_models  # noqa: F401  (importing registers the tables)
from app.tenancy import models  # noqa: F401  (importing registers the tables on Base)

logging.basicConfig(level=logging.WARNING, format="%(message)s")
logging.getLogger("alembic.runtime.migration").setLevel(logging.INFO)


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def connect_and_run() -> None:
    url = AdminSettings().database_admin_url.get_secret_value()
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline mode (--sql) is not supported; run against a database.")

asyncio.run(connect_and_run())
