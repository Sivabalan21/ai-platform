"""Who can read a document. This is the only place that decides it."""

from collections.abc import Collection
from enum import StrEnum
from uuid import UUID

from sqlalchemy import ColumnElement, and_, delete, exists, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.core.database import FOREIGN_KEY_VIOLATION, error_code
from app.documents.models import Document, DocumentReader
from app.projects.models import ProjectMember


class Access(StrEnum):
    ORGANIZATION = "organization"  # everybody in the organization
    PROJECT = "project"  # the people in the document's project
    PEOPLE = "people"  # only the people listed in document_readers


class DocumentNotFoundError(Exception):
    """No such document, or it belongs to another organization. Callers must not say which."""


class NotAReaderError(Exception):
    """The document exists in this organization, but the caller may not read it."""


class NotTheUploaderError(Exception):
    """Only the uploader decides who can read a document."""


class UnknownPersonError(Exception):
    """Somebody on the list is not in this organization."""


def can_read(user_id: UUID) -> ColumnElement[bool]:
    """SQL condition that is true for the documents this person may read.

    Use it in a query on Document, to check one document or to filter many:
        select(Document).where(can_read(user_id))

    Row-level security already hides other organizations, so this only decides within one.
    """
    in_project = exists().where(
        ProjectMember.project_id == Document.project_id, ProjectMember.user_id == user_id
    )
    on_list = exists().where(
        DocumentReader.document_id == Document.id, DocumentReader.user_id == user_id
    )
    # Nothing else gives access, not even being an admin.
    return or_(
        Document.uploaded_by == user_id,  # also after leaving the project
        Document.access == Access.ORGANIZATION.value,
        and_(Document.access == Access.PROJECT.value, in_project),
        and_(Document.access == Access.PEOPLE.value, on_list),
    )


async def find_readable_document(
    session: AsyncSession, auth: AuthContext, document_id: UUID
) -> Document:
    """Return the document, or say why not: it does not exist, or the caller may not read it."""
    result = await session.execute(
        select(Document, can_read(auth.user_id).label("readable")).where(Document.id == document_id)
    )
    row = result.one_or_none()
    if row is None:
        raise DocumentNotFoundError
    if row.readable is not True:  # an unknown answer (NULL) also means no
        raise NotAReaderError
    document: Document = row.Document
    return document


async def refuse_non_uploader(
    session: AsyncSession, auth: AuthContext, document_id: UUID, *, lock: bool = False
) -> Access:
    """Return the document's access if the caller uploaded it.

    The lock makes two changes of the same document take turns, so their lists cannot mix.
    """
    query = select(Document.uploaded_by, Document.access).where(Document.id == document_id)
    row = (await session.execute(query.with_for_update() if lock else query)).one_or_none()
    if row is None:
        raise DocumentNotFoundError
    if row.uploaded_by != auth.user_id:
        raise NotTheUploaderError
    return Access(row.access)


async def read_access(
    session: AsyncSession, auth: AuthContext, document_id: UUID
) -> tuple[Access, list[UUID]]:
    """The access setting and the listed people."""
    access = await refuse_non_uploader(session, auth, document_id)
    readers = await session.scalars(
        select(DocumentReader.user_id)
        .where(DocumentReader.document_id == document_id)
        .order_by(DocumentReader.user_id)
    )
    return access, list(readers)


async def change_access(
    session: AsyncSession,
    auth: AuthContext,
    document_id: UUID,
    *,
    access: Access,
    user_ids: Collection[UUID],
) -> None:
    """Replace the access setting and the whole list."""
    await refuse_non_uploader(session, auth, document_id, lock=True)
    await session.execute(
        update(Document).where(Document.id == document_id).values(access=access.value)
    )
    await session.execute(delete(DocumentReader).where(DocumentReader.document_id == document_id))
    if not user_ids:
        return
    try:
        await session.execute(
            insert(DocumentReader),
            [
                {"document_id": document_id, "user_id": user_id, "org_id": auth.org_id}
                for user_id in user_ids
            ],
        )
    except IntegrityError as error:
        if error_code(error) == FOREIGN_KEY_VIOLATION:
            raise UnknownPersonError from None
        raise
