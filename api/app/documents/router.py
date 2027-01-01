"""Routes for documents."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.requests import ClientDisconnect

from app.auth.context import AuthDep
from app.auth.permissions import require_permission_briefly
from app.core.dependencies import EngineDep
from app.core.storage import EmptyFileError, StorageDep, StorageError
from app.documents.uploads import MAX_FILE_BYTES, FileTooLargeError, upload_document
from app.projects.projects import NotInProjectError, ProjectNotFoundError

router = APIRouter(tags=["documents"])

UNKNOWN_TYPE = "application/octet-stream"

# No slashes or control characters, because people will save files under this name.
FileName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f/\\]+$"
    ),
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
    except FileTooLargeError:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"The file is larger than {MAX_FILE_BYTES // 1024**2} MB",
        ) from None
    except EmptyFileError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty") from None
    except ClientDisconnect:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The upload was interrupted") from None
    except StorageError as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "File storage is not available, try again later"
        ) from error


def clean_mime_type(content_type: str | None) -> str:
    """Keep only type/subtype, without extras such as the charset."""
    mime_type = (content_type or "").partition(";")[0].strip().lower()
    return mime_type if re.fullmatch(r"[\w.+-]{1,100}/[\w.+-]{1,100}", mime_type) else UNKNOWN_TYPE


@router.post(
    "/projects/{project_id}/documents",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_permission_briefly("documents:write")],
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
