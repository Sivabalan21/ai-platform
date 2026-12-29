import os

import pytest
from pydantic import SecretStr

from app.core.config import Settings


@pytest.fixture
def settings() -> Settings:
    """Defaults match the local stack and CI; environment variables override them."""
    local_login = "app_user:app_password"  # local-only placeholder from .env.example
    database_url = os.environ.get(
        "DATABASE_URL", f"postgresql+asyncpg://{local_login}@localhost:5433/platform"
    )
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    return Settings(database_url=SecretStr(database_url), redis_url=SecretStr(redis_url))
