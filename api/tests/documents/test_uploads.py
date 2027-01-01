"""Uploading documents to real object storage (needs `make up`)."""

import asyncio
import hashlib
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.types import Message

from app.auth.context import AuthContext
from app.core.config import Settings
from app.core.storage import PART_SIZE, ObjectStorage, StorageError, failure_reason, open_storage
from app.documents import uploads
from app.documents.router import clean_mime_type
from tests.documents.conftest import Bucket
from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants, query

COUNT_ROWS = "SELECT count(*) FROM documents"


async def in_chunks(*chunks: bytes) -> AsyncIterator[bytes]:
    """Sending an iterator leaves out Content-Length, so the server cannot know the size."""
    for chunk in chunks:
        yield chunk


def warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """What our own code logged."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name.startswith("app.") and record.levelno >= logging.WARNING
    ]


async def assert_nothing_stored(tenants: Tenants, bucket: Bucket) -> None:
    assert await query(tenants.admin_url, COUNT_ROWS) == [0]
    assert await bucket.files() == []
    assert await bucket.unfinished() == []


async def test_upload_stores_the_file_and_its_facts(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    content = b"Refunds take five days."

    response = await client.post(
        documents_url,
        params={"name": " Refund policy.txt "},
        content=content,
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )

    assert response.status_code == 201
    document = response.json()
    assert document["name"] == "Refund policy.txt"
    assert document["size_bytes"] == len(content)
    assert document["sha256"] == hashlib.sha256(content).hexdigest()
    assert document["mime_type"] == "text/plain"
    assert document["uploaded_by"] == (await client.get("/auth/me")).json()["user_id"]
    key = f"{tenants.org_a}/{document['id']}"
    assert await bucket.files() == [key]
    assert await bucket.read(key) == content


async def test_large_file_arrives_complete(
    client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    """More than two parts, in chunks that do not line up with the parts."""
    content = os.urandom(2 * PART_SIZE + 12_345)
    step = 1_000_003
    chunks = [content[i : i + step] for i in range(0, len(content), step)]

    response = await client.post(
        documents_url, params={"name": "big.bin"}, content=in_chunks(*chunks)
    )

    assert response.json()["sha256"] == hashlib.sha256(content).hexdigest()
    [key] = await bucket.files()
    assert await bucket.read(key) == content


async def test_announced_size_over_the_limit_is_refused_at_once(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    headers = {"Content-Length": str(uploads.MAX_FILE_BYTES + 1)}

    response = await client.post(
        documents_url, params={"name": "a"}, content=b"small", headers=headers
    )

    assert response.status_code == 413
    await assert_nothing_stored(tenants, bucket)


async def test_size_is_also_checked_while_the_file_arrives(
    tenants: Tenants,
    client: AsyncClient,
    bucket: Bucket,
    documents_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(uploads, "MAX_FILE_BYTES", 10)

    exact = await client.post(documents_url, params={"name": "a"}, content=in_chunks(b"x" * 10))
    assert exact.status_code == 201
    await query(tenants.admin_url, "DELETE FROM documents")
    for key in await bucket.files():
        await bucket.s3.delete_object(Bucket=bucket.name, Key=key)

    over = await client.post(
        documents_url, params={"name": "a"}, content=in_chunks(b"x" * 10, b"x")
    )
    assert over.status_code == 413
    await assert_nothing_stored(tenants, bucket)


async def test_empty_file_is_refused(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    response = await client.post(documents_url, params={"name": "a"}, content=b"")

    assert (response.status_code, response.json()["detail"]) == (422, "The file is empty")
    await assert_nothing_stored(tenants, bucket)


@pytest.mark.parametrize(
    "name",
    ["", "  ", "../secret", "a\\b", "a\nb", "x" * 256, ".", " .. "]
    + [f"a{invisible}fdp.exe" for invisible in "\u00ad\u061c\u200b\u2028\u2029\u202e\u2060\ufeff"],
)
async def test_bad_file_names_are_refused(
    client: AsyncClient, documents_url: str, name: str
) -> None:
    response = await client.post(documents_url, params={"name": name}, content=b"x")

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("person", "status"),
    [("Chen", 403), ("Asha", 403), ("Fatima", 403)],  # an engineer, the admin and a viewer
)
async def test_only_people_in_the_project_can_upload(
    tenants: Tenants,
    client: AsyncClient,
    log_in: LogIn,
    bucket: Bucket,
    documents_url: str,
    person: str,
    status: int,
) -> None:
    await log_in(person)

    response = await client.post(documents_url, params={"name": "a"}, content=b"x")

    assert response.status_code == status
    await assert_nothing_stored(tenants, bucket)


async def test_losing_access_during_the_upload_leaves_nothing_behind(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    """The file is already stored when the second check fails, so it has to be deleted again."""

    async def removed_halfway() -> AsyncIterator[bytes]:
        yield b"first half"
        await query(tenants.admin_url, "DELETE FROM project_members")
        yield b"second half"

    response = await client.post(documents_url, params={"name": "a"}, content=removed_halfway())

    assert response.status_code == 403
    await assert_nothing_stored(tenants, bucket)


async def test_project_deleted_during_the_upload_leaves_nothing_behind(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    async def deleted_halfway() -> AsyncIterator[bytes]:
        yield b"first half"
        await query(tenants.admin_url, "DELETE FROM projects")
        yield b"second half"

    response = await client.post(documents_url, params={"name": "a"}, content=deleted_halfway())

    assert response.status_code == 404
    await assert_nothing_stored(tenants, bucket)


async def test_failed_cleanup_does_not_hide_the_reason(
    tenants: Tenants,
    client: AsyncClient,
    bucket: Bucket,
    documents_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fails(self: ObjectStorage, key: str) -> None:
        raise StorageError

    async def removed_halfway() -> AsyncIterator[bytes]:
        yield b"x"
        await query(tenants.admin_url, "DELETE FROM project_members")

    monkeypatch.setattr(ObjectStorage, "delete", fails)
    response = await client.post(documents_url, params={"name": "a"}, content=removed_halfway())

    assert response.status_code == 403


async def test_file_is_kept_when_the_commit_may_have_worked(
    tenants: Tenants,
    client: AsyncClient,
    bucket: Bucket,
    documents_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Postgres saves the row, but the connection breaks before it can tell us."""
    real = uploads.open_tenant_session
    finished = []

    @asynccontextmanager
    async def answer_lost(engine: AsyncEngine, auth: AuthContext) -> AsyncIterator[AsyncSession]:
        async with real(engine, auth) as session:
            yield session
        finished.append(True)
        if len(finished) == 2:  # the first one only checks access
            raise ConnectionError

    monkeypatch.setattr(uploads, "open_tenant_session", answer_lost)
    response = await client.post(documents_url, params={"name": "a"}, content=b"x")

    assert response.status_code == 500
    [document_id] = await query(tenants.admin_url, "SELECT id FROM documents")
    assert await bucket.files() == [f"{tenants.org_a}/{document_id}"]


async def test_upload_that_takes_too_long_is_stopped(
    tenants: Tenants,
    client: AsyncClient,
    bucket: Bucket,
    documents_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(uploads, "UPLOAD_TIMEOUT", timedelta(seconds=1))

    async def stalled() -> AsyncIterator[bytes]:
        yield b"x" * PART_SIZE
        await asyncio.sleep(30)

    response = await client.post(documents_url, params={"name": "a"}, content=stalled())

    assert response.status_code == 408
    await assert_nothing_stored(tenants, bucket)


async def test_no_database_connection_is_held_while_the_file_arrives(
    tenants: Tenants, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    """Otherwise a few slow uploads would use up the pool and stop every other request."""
    in_transaction = (
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
        "AND usename = 'app_user' AND state <> 'idle'"
    )
    busy = []

    async def watched() -> AsyncIterator[bytes]:
        yield b"first half"
        busy.extend(await query(tenants.admin_url, in_transaction))
        yield b"second half"

    response = await client.post(documents_url, params={"name": "a"}, content=watched())

    assert response.status_code == 201
    assert busy == [0]


async def test_interrupted_upload_leaves_nothing_behind(
    tenants: Tenants, app: FastAPI, bucket: Bucket
) -> None:
    async def interrupted() -> AsyncIterator[bytes]:
        yield b"x" * PART_SIZE  # enough for the first part to be sent
        assert len(await bucket.unfinished()) == 1  # otherwise this test proves nothing
        raise ConnectionError

    storage: ObjectStorage = app.state.storage
    with pytest.raises(ConnectionError):
        await storage.upload(f"{tenants.org_a}/{uuid4()}", interrupted())

    await assert_nothing_stored(tenants, bucket)


async def test_dropped_connection_leaves_nothing_behind(
    tenants: Tenants, app: FastAPI, client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    """Talks to the app directly, because the test client cannot hang up halfway."""
    sent: list[Message] = []
    unfinished = []

    async def receive() -> Message:
        if not unfinished:
            unfinished.append(0)
            return {"type": "http.request", "body": b"x" * PART_SIZE, "more_body": True}
        unfinished.append(len(await bucket.unfinished()))
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    token = client.headers["Authorization"].encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": documents_url,
        "query_string": b"name=a",
        "headers": [(b"host", b"test"), (b"authorization", token)],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    await app(scope, receive, send)

    assert unfinished[1] == 1  # the upload had already started, or this test proves nothing
    assert sent[0]["status"] == 400
    await assert_nothing_stored(tenants, bucket)


async def test_storage_that_is_down_gives_503(
    tenants: Tenants,
    app: FastAPI,
    client: AsyncClient,
    documents_url: str,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    unreachable = settings.model_copy(update={"s3_endpoint": "http://localhost:1"})
    async with open_storage(unreachable) as storage:
        app.state.storage = storage
        response = await client.post(documents_url, params={"name": "secret plan"}, content=b"x")

    assert response.status_code == 503
    assert "localhost" not in response.text
    assert warnings(caplog)[-1] == "file storage failed: EndpointConnectionError"
    assert "secret plan" not in "".join(warnings(caplog))
    assert await query(tenants.admin_url, COUNT_ROWS) == [0]


async def test_refusal_by_storage_is_logged_without_secrets(
    app: FastAPI,
    client: AsyncClient,
    documents_url: str,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    wrong = settings.model_copy(update={"s3_secret_key": SecretStr("a wrong key")})
    async with open_storage(wrong) as storage:
        app.state.storage = storage
        response = await client.post(documents_url, params={"name": "secret plan"}, content=b"x")

    assert response.status_code == 503
    assert warnings(caplog)[-1] == "file storage failed: ClientError SignatureDoesNotMatch"


@pytest.mark.parametrize("answer", [{}, {"Error": {"Code": "x\ny /secret"}}])
def test_strange_error_codes_are_not_logged(answer: dict[str, dict[str, str]]) -> None:
    assert failure_reason(ClientError(answer, "PutObject")) == "ClientError with unknown code"


@pytest.mark.parametrize(
    "name", ["\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645.txt", "..a", "a b.txt"]
)
async def test_unusual_but_harmless_names_are_accepted(
    client: AsyncClient, documents_url: str, name: str
) -> None:
    response = await client.post(documents_url, params={"name": name}, content=b"x")

    assert (response.status_code, response.json()["name"]) == (201, name)


async def test_project_with_documents_cannot_be_deleted(
    client: AsyncClient, bucket: Bucket, documents_url: str
) -> None:
    await client.post(documents_url, params={"name": "a"}, content=b"x")
    project = documents_url.removesuffix("/documents")

    assert (await client.delete(project)).status_code == 409
    assert (await client.get(project)).status_code == 200


@pytest.mark.parametrize(
    ("header", "stored"),
    [
        ("application/pdf", "application/pdf"),
        ("Text/HTML; charset=utf-8", "text/html"),
        (None, "application/octet-stream"),
        ("", "application/octet-stream"),
        ("not a type", "application/octet-stream"),
        ("text/<script>", "application/octet-stream"),
        ("text/pl\u00e4in", "application/octet-stream"),
    ],
)
def test_mime_type_is_cleaned(header: str | None, stored: str) -> None:
    assert clean_mime_type(header) == stored
