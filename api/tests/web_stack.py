"""The real API for the browser tests in web/e2e, on a temporary database (needs `make up`).

Run by Playwright: python -m tests.web_stack
"""

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

import uvicorn
from aiobotocore.session import get_session
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from app.core.config import Settings
from app.main import create_app
from app.tenancy import seed
from tests.conftest import LOCAL_ADMIN_LOGIN, temporary_database
from tests.tenancy.helpers import run_sql

PORT = int(os.environ["E2E_API_PORT"])
LOG_FILE = os.environ["E2E_API_LOG"]  # the tests read the links in our emails from here
# Acme B has used 85% of its budget, so its admin must see the warning.
SPEND = """
    INSERT INTO llm_calls (org_id, feature, provider, model, status, attempts, latency_ms,
        input_tokens, cached_input_tokens, cache_write_input_tokens, output_tokens, cost_usd)
    SELECT id, 'gateway_test', 'openai', 'gpt-6-luna', 'succeeded', 1, 5, 100, 0, 0, 50, 8.5
    FROM organizations WHERE slug = 'acme-b'
"""


def settings_for(admin_url: str) -> Settings:
    app_url = make_url(admin_url).set(username="app_user", password="app_password")  # noqa: S106
    return Settings(
        app_env="local",
        database_url=SecretStr(app_url.render_as_string(hide_password=False)),
        redis_url=SecretStr("redis://localhost:6379/15"),
        secret_key=SecretStr("browser-test-key-" * 3),
        s3_endpoint="http://localhost:9000",
        s3_access_key=SecretStr("documents_user"),
        s3_secret_key=SecretStr("documents_password"),
        s3_bucket="documents",
        # Off even when .env has real keys, so that no test can ever spend money.
        anthropic_api_key=SecretStr(""),
        openai_api_key=SecretStr(""),
        ollama_base_url=os.environ["E2E_OLLAMA_URL"],
        google_client_id="",
        google_client_secret=SecretStr(""),
        public_url=os.environ["E2E_WEB_URL"],
        email_from="",  # written to the log, never sent
        trace_content_mode="metadata",
        langfuse_public_key=SecretStr(""),
        langfuse_secret_key=SecretStr(""),
        llm_requests_per_minute=1_000,
        llm_tokens_per_minute=100_000,
        public_requests_per_minute=1_000,
        uploads_per_minute=1_000,
        emails_per_address_per_hour=1_000,
        emails_per_organization_per_hour=1_000,
    )


async def delete_files(settings: Settings, org_ids: list[str]) -> None:
    """The database is temporary, but the bucket is the one of the local stack."""
    async with get_session().create_client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
    ) as s3:
        for org_id in org_ids:
            page = await s3.list_objects_v2(Bucket=settings.s3_bucket, Prefix=f"{org_id}/")
            for item in page.get("Contents", []):
                await s3.delete_object(Bucket=settings.s3_bucket, Key=item["Key"])


def main() -> None:
    assert LOCAL_ADMIN_LOGIN  # only ever used with the local stack
    # Uvicorn passes the signal on when it is done. Leave normally, so the database is dropped.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with temporary_database() as url:
        os.environ.update(DATABASE_ADMIN_URL=url, APP_ENV="local")
        command.upgrade(Config(toml_file=Path(__file__).parents[1] / "pyproject.toml"), "head")
        asyncio.run(seed.main())
        run_sql(url, SPEND)
        settings = settings_for(url)
        app = create_app(settings)
        logging.getLogger().addHandler(logging.FileHandler(LOG_FILE, mode="w"))
        try:
            uvicorn.run(app, port=PORT, log_config=None)
        finally:
            org_ids = run_sql(url, "SELECT id FROM organizations")
            asyncio.run(delete_files(settings, org_ids))


if __name__ == "__main__":
    main()
