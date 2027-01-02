"""Amazon S3 without stored keys. Signing a link is only a calculation, so nothing connects."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.storage import open_storage


async def test_links_use_the_credentials_of_the_server(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The library looks here before it asks the server for the credentials of its role.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "from-the-role")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "made-up")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "temporary")
    changes = {
        "s3_endpoint": "",
        "s3_access_key": SecretStr(""),
        "s3_secret_key": SecretStr(""),
        "s3_region": "us-east-2",
        "s3_bucket": "some-documents",
    }

    async with open_storage(settings.model_copy(update=changes)) as storage:
        link = await storage.sign_download(
            "org/file", file_name="a.txt", lifetime=timedelta(minutes=5)
        )

    parts = urlsplit(link)
    assert (parts.scheme, parts.netloc) == ("https", "s3.us-east-2.amazonaws.com")
    assert parts.path == "/some-documents/org/file"
    query = parse_qs(parts.query)
    assert query["X-Amz-Credential"][0].startswith("from-the-role/")
    assert query["X-Amz-Security-Token"] == ["temporary"]
