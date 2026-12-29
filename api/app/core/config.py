"""Application settings, read from environment variables or the .env file in the repo root."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio.connection import parse_url
from sqlalchemy import make_url

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Required fields have no default, so a missing one stops the app at startup."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        extra="ignore",  # .env also holds settings for features that do not exist yet
        hide_input_in_errors=True,  # never print secret values in validation errors
    )

    app_env: str = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr
    redis_url: SecretStr

    @field_validator("log_level", mode="before")
    @classmethod
    def accept_lowercase_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("database_url", "redis_url")
    @classmethod
    def url_must_parse(cls, value: SecretStr, info: ValidationInfo) -> SecretStr:
        """Fail here, because later URL errors quote part of the password in the startup log.

        Each URL is checked by the library that will use it, because parsers disagree about
        passwords that contain characters such as @ and :.
        """
        parse = make_url if info.field_name == "database_url" else parse_url
        try:
            parse(value.get_secret_value())
        except Exception:
            raise ValueError("not a valid URL; percent-encode special characters") from None
        return value
