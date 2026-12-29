from sqlalchemy import text

from app.core.config import Settings
from app.core.dependencies import open_connections


async def test_app_role_cannot_skip_row_level_security(settings: Settings) -> None:
    query = "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
    async with open_connections(settings) as (engine, _), engine.connect() as connection:
        assert await connection.scalar(text(query)) is False
