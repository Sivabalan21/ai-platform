"""Application settings, read from environment variables or the .env file in the repo root."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Required fields have no default, so a missing one stops the app at startup."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        extra="ignore",  # .env also holds settings for features that do not exist yet
        hide_input_in_errors=True,  # never print secret values in validation errors
    )

    app_env: str = "local"
    log_level: str = "INFO"
    database_url: SecretStr
    redis_url: SecretStr
