"""Application settings, read from environment variables or the .env file in the repo root."""

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
MODEL_CONFIG = SettingsConfigDict(
    env_file=ENV_FILE,
    extra="ignore",  # .env also holds settings for features that do not exist yet
    hide_input_in_errors=True,  # never print secret values in validation errors
)


def check_url(value: SecretStr, build: Callable[[str], object]) -> SecretStr:
    """Fail here, because later URL errors quote part of the password in the startup log.

    Build the real client, which does not connect, because a separate parser can accept a
    URL that the client later rejects.
    """
    try:
        build(value.get_secret_value())
    except Exception:
        raise ValueError(
            "not a valid URL; check the scheme and options, percent-encode special characters"
        ) from None
    return value


def encrypted_or_internal(url: str) -> bool:
    """True for https, and for http to this machine or to a Docker service such as langfuse-web.

    Names on the internet have a dot. Names that only Docker knows do not, except the one for the
    machine that it runs on.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    here = ("127.0.0.1", "::1", "host.docker.internal")
    internal = host in here or not any(mark in host for mark in ".:")
    return bool(host) and (parts.scheme == "https" or (parts.scheme == "http" and internal))


class Settings(BaseSettings):
    """Required fields have no default, so a missing one stops the app at startup."""

    model_config = MODEL_CONFIG

    # "local" allows sample data and invite secrets in the log, so it must be set on purpose.
    app_env: str = "production"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr
    redis_url: SecretStr
    # Signs access tokens. Anyone who knows it can log in as any user of any organization.
    secret_key: SecretStr = Field(min_length=32)
    # Object storage for uploaded files. Without an endpoint this is Amazon S3. Without keys, the
    # credentials come from the role of the server, so there is none to store.
    s3_endpoint: str = ""
    s3_region: str = "us-east-1"  # MinIO accepts this default
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_bucket: str
    # Google login is off while the first two are empty.
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    # Must match a redirect URI that is registered at Google exactly. It belongs to the web app,
    # which passes the request on to our callback route.
    google_redirect_url: str = "http://localhost:3001/auth/google/callback"
    # The address of the web app, for links in emails.
    public_url: str = "http://localhost:3001"
    # The sender of our emails. While it is empty, local development writes them to the log, and
    # elsewhere everything that needs an email is off.
    email_from: str = ""
    ses_region: str = "us-east-1"
    emails_per_address_per_hour: int = Field(default=5, gt=0)
    emails_per_organization_per_hour: int = Field(default=50, gt=0)  # invites and join requests
    # LLM providers. Each one is off while its key, or the address for Ollama, is empty.
    anthropic_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.openai.com/v1"  # other services offer the same API
    ollama_base_url: str = ""
    # LLM limits of an organization, unless it has its own in the database.
    llm_requests_per_minute: int = Field(default=60, gt=0)
    llm_tokens_per_minute: int = Field(default=100_000, gt=0)  # input and output together
    monthly_budget_usd: Decimal = Field(default=Decimal(10), ge=0)
    # Signup, login and other routes that work without a login, per address
    public_requests_per_minute: int = Field(default=30, gt=0)
    uploads_per_minute: int = Field(default=60, gt=0)  # per person
    # What traces of LLM calls contain, unless an organization chose for itself. "full" includes
    # prompts and answers, so it must be set on purpose.
    trace_content_mode: Literal["full", "metadata"] = "metadata"
    # Where traces go. Tracing is off while a key is empty.
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = "http://localhost:3000"

    @field_validator("log_level", mode="before")
    @classmethod
    def accept_lowercase_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("public_url")
    @classmethod
    def no_slash_at_the_end(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("database_url", "redis_url")
    @classmethod
    def url_must_be_usable(cls, value: SecretStr, info: ValidationInfo) -> SecretStr:
        build = create_async_engine if info.field_name == "database_url" else Redis.from_url
        return check_url(value, build)

    @model_validator(mode="after")
    def keys_and_prompts_must_be_encrypted(self) -> Self:
        """Check the addresses that are in use. Over http, others could read what we send there."""
        openai = self.openai_api_key.get_secret_value()
        tracing = (
            self.langfuse_public_key.get_secret_value()
            and self.langfuse_secret_key.get_secret_value()
        )
        addresses = {
            "OPENAI_BASE_URL": self.openai_base_url if openai else "",
            "OLLAMA_BASE_URL": self.ollama_base_url,
            "LANGFUSE_HOST": self.langfuse_host if tracing else "",
        }
        for name, url in addresses.items():
            if url and self.app_env != "local" and not encrypted_or_internal(url):
                raise ValueError(f"{name} must use https, unless it is on the same machine")
        return self

    @model_validator(mode="after")
    def storage_must_be_complete(self) -> Self:
        keys = (self.s3_access_key.get_secret_value(), self.s3_secret_key.get_secret_value())
        if any((self.s3_endpoint, *keys)) and not all((self.s3_endpoint, *keys)):
            raise ValueError(
                "set S3_ENDPOINT, S3_ACCESS_KEY and S3_SECRET_KEY, or none of them on Amazon S3"
            )
        return self

    @model_validator(mode="after")
    def email_links_must_be_encrypted(self) -> Self:
        """They carry secrets. This also notices a forgotten PUBLIC_URL."""
        if (
            self.email_from
            and self.app_env != "local"
            and urlsplit(self.public_url).scheme != "https"
        ):
            raise ValueError("PUBLIC_URL must use https when EMAIL_FROM is set")
        return self


class AdminSettings(BaseSettings):
    """The admin database login, for migrations and sample data. The running API never loads it."""

    model_config = MODEL_CONFIG

    app_env: str = "production"
    database_admin_url: SecretStr

    @field_validator("database_admin_url")
    @classmethod
    def url_must_be_usable(cls, value: SecretStr) -> SecretStr:
        return check_url(value, create_async_engine)
