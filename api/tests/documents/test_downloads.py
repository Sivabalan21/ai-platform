"""Downloading documents through links that expire (needs `make up`)."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.documents import router
from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants


@pytest.fixture
async def browser() -> AsyncIterator[AsyncClient]:
    """Talks to the real storage, without our login token."""
    async with AsyncClient(trust_env=False) as browser:
        yield browser


async def test_link_downloads_the_file(
    client: AsyncClient, browser: AsyncClient, document: str
) -> None:
    answer = await client.get(f"{document}/download")

    assert answer.status_code == 200
    assert answer.headers["Cache-Control"] == "no-store"
    left = datetime.fromisoformat(answer.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)
    url = answer.json()["url"]
    assert parse_qs(urlsplit(url).query)["X-Amz-Expires"] == ["300"]  # what storage enforces

    file = await browser.get(url)
    assert (file.status_code, file.content) == (200, b"x")


async def test_file_is_saved_under_its_own_name_and_never_shown(
    client: AsyncClient, browser: AsyncClient, documents_url: str, document: str
) -> None:
    """An HTML file that opens in the browser could run scripts."""
    uploaded = await client.post(
        documents_url,
        params={"name": 'Größe "1"; a=b.html'},
        content=b"<script>alert(1)</script>",
        headers={"Content-Type": "text/html"},
    )
    link = await client.get(f"/documents/{uploaded.json()['id']}/download")

    file = await browser.get(link.json()["url"])

    expected = "attachment; filename*=UTF-8''Gr%C3%B6%C3%9Fe%20%221%22%3B%20a%3Db.html"
    assert file.headers["Content-Disposition"] == expected
    assert "html" not in file.headers["Content-Type"]


async def test_link_stops_working(
    client: AsyncClient, browser: AsyncClient, document: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router, "DOWNLOAD_LIFETIME", timedelta(seconds=2))
    url = (await client.get(f"{document}/download")).json()["url"]
    assert (await browser.get(url)).status_code == 200

    await asyncio.sleep(3.1)  # the signature counts in whole seconds

    expired = await browser.get(url)
    assert expired.status_code == 403
    assert "expired" in expired.text


async def test_link_cannot_be_changed(
    tenants: Tenants, client: AsyncClient, browser: AsyncClient, document: str
) -> None:
    url = (await client.get(f"{document}/download")).json()["url"]
    document_id = document.removeprefix("/documents/")

    for changed in (
        url.replace("X-Amz-Expires=300", "X-Amz-Expires=3000"),
        url.replace(document_id, str(uuid4())),
        url.replace(str(tenants.org_a), str(tenants.org_b)),
        url.partition("?")[0],  # no signature at all
    ):
        assert changed != url
        assert (await browser.get(changed)).status_code == 403


async def test_only_readers_get_a_link(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, document: str
) -> None:
    await log_in("Chen")  # same organization, but not in the project
    refused = await client.get(f"{document}/download")
    assert refused.status_code == 403
    assert "url" not in refused.json()

    await log_in("Hana", tenants.org_b)
    for url in (document, f"/documents/{uuid4()}"):
        hidden = await client.get(f"{url}/download")
        assert (hidden.status_code, hidden.json()["detail"]) == (404, "Document not found")
