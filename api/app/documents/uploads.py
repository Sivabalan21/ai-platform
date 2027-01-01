"""Storing an uploaded file together with its row in the database."""

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth.context import AuthContext
from app.auth.permissions import refuse_without_permission
from app.core.database import FOREIGN_KEY_VIOLATION, error_code
from app.core.storage import ObjectStorage, StorageError
from app.documents.models import Document
from app.projects.projects import ProjectNotFoundError, find_project, refuse_outsider
from app.tenancy.dependencies import open_tenant_session

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 50 * 1024 * 1024
# Stops a caller from keeping uploads open forever. The largest file needs about 90 KB/s.
UPLOAD_TIMEOUT = timedelta(minutes=10)


class FileTooLargeError(Exception):
    """The file is larger than MAX_FILE_BYTES."""


class UploadTooSlowError(Exception):
    """The file did not arrive within UPLOAD_TIMEOUT."""


def storage_key(org_id: UUID, document_id: UUID) -> str:
    """Where the file is stored. It never contains the file name, which the uploader chooses."""
    return f"{org_id}/{document_id}"


class FileMeter:
    """Measures and hashes a file while it passes through."""

    def __init__(self) -> None:
        self.size = 0
        self._hash = hashlib.sha256()

    @property
    def sha256(self) -> str:
        return self._hash.hexdigest()

    async def read(self, chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
        """Count what really arrives, because the announced size can be missing or wrong."""
        async for chunk in chunks:
            self.size += len(chunk)
            if self.size > MAX_FILE_BYTES:
                raise FileTooLargeError
            self._hash.update(chunk)
            yield chunk


async def refuse_upload(session: AsyncSession, auth: AuthContext, project_id: UUID) -> None:
    """Raise unless the caller may add documents to this project right now."""
    await refuse_without_permission(session, auth, "documents:write")
    await find_project(session, project_id)
    await refuse_outsider(session, auth, project_id)


async def save_row(session: AsyncSession, document: dict[str, object]) -> Document:
    try:
        row: Document | None = await session.scalar(
            insert(Document).values(document).returning(Document)
        )
    except IntegrityError as error:
        if error_code(error) == FOREIGN_KEY_VIOLATION:  # the project was deleted a moment ago
            raise ProjectNotFoundError from None
        raise
    assert row is not None  # noqa: S101  (the statement always returns its row)
    return row


async def upload_document(
    engine: AsyncEngine,
    storage: ObjectStorage,
    auth: AuthContext,
    *,
    project_id: UUID,
    name: str,
    mime_type: str,
    chunks: AsyncIterator[bytes],
) -> Document:
    """Store the file first and its row second, so that every row has a file.

    An upload can take minutes, so no database connection is held while the file arrives.
    """
    async with open_tenant_session(engine, auth) as session:
        await refuse_upload(session, auth, project_id)

    document_id = uuid4()
    key = storage_key(auth.org_id, document_id)
    meter = FileMeter()
    committing = False
    try:
        await store_in_time(storage, key, meter.read(chunks))
        async with open_tenant_session(engine, auth) as session:
            # Check again: the caller may have lost access while the file was arriving.
            await refuse_upload(session, auth, project_id)
            document = await save_row(
                session,
                {
                    "id": document_id,
                    "org_id": auth.org_id,
                    "project_id": project_id,
                    "name": name,
                    "size_bytes": meter.size,
                    "sha256": meter.sha256,
                    "mime_type": mime_type,
                    "uploaded_by": auth.user_id,
                },
            )
            committing = True  # the commit happens when this block ends
    except BaseException:
        # No transaction covers both systems, so undo the first step ourselves.
        if committing:
            # The row may be saved even though we got an error, for example when the connection
            # broke before the answer. A file without a row is harmless, the opposite is not.
            logger.warning("kept the file %s, because its row may be saved", key)
        else:
            await discard_file(storage, key)
        raise
    return document


async def store_in_time(storage: ObjectStorage, key: str, chunks: AsyncIterator[bytes]) -> None:
    try:
        async with asyncio.timeout(UPLOAD_TIMEOUT.total_seconds()):
            await storage.upload(key, chunks)
    except TimeoutError:
        raise UploadTooSlowError from None


async def discard_file(storage: ObjectStorage, key: str) -> None:
    try:
        await storage.delete(key)
    except StorageError:
        # Do not hide the error that made us stop. The file stays, but no row points to it.
        logger.warning("could not delete the unused file %s", key, exc_info=True)
