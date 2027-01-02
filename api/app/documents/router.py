"""Routes for documents."""

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sqlalchemy import select
from starlette.requests import ClientDisconnect

from app.auth.context import AuthDep
from app.auth.fields import RequestBody
from app.auth.permissions import require_permission, require_permission_briefly
from app.core.dependencies import EngineDep
from app.core.storage import EmptyFileError, StorageDep, StorageError
from app.documents.access import (
    Access,
    DocumentNotFoundError,
    NotAReaderError,
    NotTheUploaderError,
    UnknownPersonError,
    can_read,
    change_access,
    find_readable_document,
    read_access,
)
from app.documents.models import Document
from app.documents.uploads import (
    MAX_FILE_BYTES,
    FileTooLargeError,
    UploadTooSlowError,
    storage_key,
    upload_document,
)
from app.limits.dependencies import LimitUploads
from app.projects.projects import NotInProjectError, ProjectNotFoundError
from app.tenancy.dependencies import TenantSession

logger = logging.getLogger(__name__)

router = APIRouter(tags=["documents"])

UNKNOWN_TYPE = "application/octet-stream"
# A link keeps working after somebody loses access, so this is how long that can last.
DOWNLOAD_LIFETIME = timedelta(minutes=5)


def refuse_folder_name(name: str) -> str:
    if name in {".", ".."}:  # these mean "this folder" and "the folder above"
        raise ValueError("not a file name")
    return name


# No slashes or control characters, because people will save files under this name. The \u ones are
# invisible. Some reverse the reading direction, which can make "x.exe" look like a PDF, and others
# start a new line or make two different names look the same. The list is not complete: U+200C and
# U+200D are also invisible, but Persian, Hindi and emoji need them.
FileName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=255,
        pattern=r"^[^\x00-\x1f\x7f-\x9f/\\\u00ad\u061c\u200b\u200e\u200f\u2028-\u202e\u2060\u2066-\u2069\ufeff]+$",
    ),
    AfterValidator(refuse_folder_name),
]


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    name: str
    size_bytes: int
    sha256: str
    mime_type: str
    uploaded_by: UUID | None  # empty when that account was deleted
    created_at: datetime
    access: Access


class DownloadResponse(BaseModel):
    url: str
    expires_at: datetime


class DocumentAccess(RequestBody):
    """Who can read a document, besides its uploader."""

    access: Access
    user_ids: Annotated[set[UUID], Field(max_length=200)] = set()

    @model_validator(mode="after")
    def list_needs_people(self) -> "DocumentAccess":
        # Ignoring the list would let the uploader believe that only these people can read it.
        if self.user_ids and self.access is not Access.PEOPLE:
            raise ValueError("user_ids can only be used when access is people")
        return self


@contextmanager
def document_errors() -> Iterator[None]:
    """Turn the errors of the document functions into responses."""
    try:
        yield
    except ProjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found") from None
    except NotInProjectError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only people in this project can add documents"
        ) from None
    except DocumentNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found") from None
    except NotAReaderError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "You do not have access to this document"
        ) from None
    except NotTheUploaderError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only the person who uploaded this document can do this"
        ) from None
    except UnknownPersonError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Somebody on the list is not a member"
        ) from None
    except FileTooLargeError:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"The file is larger than {MAX_FILE_BYTES // 1024**2} MB",
        ) from None
    except UploadTooSlowError:
        raise HTTPException(status.HTTP_408_REQUEST_TIMEOUT, "The upload took too long") from None
    except EmptyFileError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty") from None
    except ClientDisconnect:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The upload was interrupted") from None
    except StorageError as error:
        logger.warning("file storage failed: %s", error)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "File storage is not available, try again later"
        ) from error


def clean_mime_type(content_type: str | None) -> str:
    """Keep only type/subtype, without extras such as the charset."""
    mime_type = (content_type or "").partition(";")[0].strip().lower()
    known = re.fullmatch(r"[\w.+-]{1,100}/[\w.+-]{1,100}", mime_type, re.ASCII)
    return mime_type if known else UNKNOWN_TYPE


@router.post(
    "/projects/{project_id}/documents",
    status_code=status.HTTP_201_CREATED,
    dependencies=[LimitUploads, require_permission_briefly("documents:write")],
    openapi_extra={  # lets /docs offer a file picker, because the handler reads the raw body
        "requestBody": {
            "required": True,
            "content": {UNKNOWN_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def post_document(
    project_id: UUID,
    name: Annotated[FileName, Query()],
    request: Request,
    auth: AuthDep,
    engine: EngineDep,
    storage: StorageDep,
    content_type: Annotated[str | None, Header()] = None,
    content_length: Annotated[int | None, Header()] = None,
) -> DocumentResponse:
    """Upload a file as the raw request body. The caller must be in the project."""
    with document_errors():
        if content_length is not None and content_length > MAX_FILE_BYTES:
            raise FileTooLargeError  # no need to receive it first
        document = await upload_document(
            engine,
            storage,
            auth,
            project_id=project_id,
            name=name,
            mime_type=clean_mime_type(content_type),
            chunks=request.stream(),
        )
    return DocumentResponse.model_validate(document)


@router.get("/documents", dependencies=[require_permission("documents:read")])
async def get_documents(
    auth: AuthDep,
    session: TenantSession,
    project_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[DocumentResponse]:
    """List the documents the caller can read, newest first."""
    query = select(Document).where(can_read(auth.user_id))
    if project_id is not None:
        query = query.where(Document.project_id == project_id)
    rows = await session.scalars(
        query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    )
    return [DocumentResponse.model_validate(document) for document in rows]


@router.get("/documents/{document_id}", dependencies=[require_permission("documents:read")])
async def get_document(
    document_id: UUID, auth: AuthDep, session: TenantSession
) -> DocumentResponse:
    """Facts about one document, without the file."""
    with document_errors():
        document = await find_readable_document(session, auth, document_id)
    return DocumentResponse.model_validate(document)


@router.get(
    "/documents/{document_id}/download", dependencies=[require_permission("documents:read")]
)
async def get_download_link(
    document_id: UUID,
    auth: AuthDep,
    session: TenantSession,
    storage: StorageDep,
    response: Response,
) -> DownloadResponse:
    """A link for downloading the file directly from storage. Do not send our token with it."""
    expires_at = datetime.now(UTC) + DOWNLOAD_LIFETIME
    with document_errors():
        document = await find_readable_document(session, auth, document_id)
        url = await storage.sign_download(
            storage_key(document.org_id, document.id),
            file_name=document.name,
            lifetime=DOWNLOAD_LIFETIME,
        )
    response.headers["Cache-Control"] = "no-store"  # the link works like a password
    return DownloadResponse(url=url, expires_at=expires_at)


@router.get("/documents/{document_id}/access", dependencies=[require_permission("documents:write")])
async def get_document_access(
    document_id: UUID, auth: AuthDep, session: TenantSession
) -> DocumentAccess:
    """Who can read the document. Only the uploader sees this."""
    with document_errors():
        access, user_ids = await read_access(session, auth, document_id)
    return DocumentAccess(access=access, user_ids=set(user_ids))


@router.put("/documents/{document_id}/access", dependencies=[require_permission("documents:write")])
async def put_document_access(
    document_id: UUID, body: DocumentAccess, auth: AuthDep, session: TenantSession
) -> DocumentAccess:
    """Replace who can read the document. "people" with an empty list means only the uploader."""
    with document_errors():
        await change_access(session, auth, document_id, access=body.access, user_ids=body.user_ids)
    return body
