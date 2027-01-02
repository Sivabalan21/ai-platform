"""Object storage for files: MinIO locally, and anything else that speaks the S3 API."""

import logging
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, cast
from urllib.parse import quote

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, Request

from app.core.config import Settings

if TYPE_CHECKING:  # these packages are installed only for development
    from types_aiobotocore_s3 import S3Client
    from types_aiobotocore_s3.type_defs import CompletedPartTypeDef

logger = logging.getLogger(__name__)

PART_SIZE = 8 * 1024 * 1024  # S3 needs at least 5 MB for every part except the last


class StorageError(Exception):
    """Object storage refused the request or cannot be reached. Its text is safe to log."""


class EmptyFileError(Exception):
    """The file has no content."""


def failure_reason(error: BotoCoreError | ClientError) -> str:
    """The kind of error, such as "ClientError AccessDenied". The full text can contain URLs."""
    kind = type(error).__name__
    if isinstance(error, ClientError):
        code = str(error.response.get("Error", {}).get("Code", ""))
        return f"{kind} {code if re.fullmatch('[A-Za-z0-9]{1,64}', code) else 'with unknown code'}"
    return kind


@contextmanager
def storage_errors() -> Iterator[None]:
    try:
        yield
    except (BotoCoreError, ClientError) as error:
        raise StorageError(failure_reason(error)) from error


async def in_parts(chunks: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """Join small network chunks into parts of PART_SIZE. The last part can be smaller."""
    buffer = bytearray()
    async for chunk in chunks:
        buffer += chunk
        while len(buffer) >= PART_SIZE:
            with memoryview(buffer) as view:  # slicing the buffer itself would make a second copy
                part = bytes(view[:PART_SIZE])
            del buffer[:PART_SIZE]  # before the yield, or both copies stay while it is sent
            yield part
            del part  # or it stays in memory while the next one arrives
    if buffer:
        yield bytes(buffer)


class ObjectStorage:
    def __init__(self, client: "S3Client", bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    async def upload(self, key: str, chunks: AsyncIterator[bytes]) -> None:
        """Store a file while it arrives. About two parts are in memory at a time.

        The file appears under its key only when the last step succeeds.
        """
        with storage_errors():
            started = await self._client.create_multipart_upload(Bucket=self._bucket, Key=key)
        upload_id = started["UploadId"]
        parts: list[CompletedPartTypeDef] = []
        try:
            async for data in in_parts(chunks):
                number = len(parts) + 1
                with storage_errors():
                    part = await self._client.upload_part(
                        Bucket=self._bucket,
                        Key=key,
                        UploadId=upload_id,
                        PartNumber=number,
                        Body=data,
                    )
                del data  # before waiting for the next part
                parts.append({"PartNumber": number, "ETag": part["ETag"]})
            if not parts:
                raise EmptyFileError
            with storage_errors():
                await self._client.complete_multipart_upload(
                    Bucket=self._bucket,
                    Key=key,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},
                )
        except BaseException:  # also when the client disconnects or the server stops
            await self._abort(key, upload_id)
            raise

    async def _abort(self, key: str, upload_id: str) -> None:
        """Delete the parts sent so far. They take up space but are not listed as a file."""
        try:
            await self._client.abort_multipart_upload(
                Bucket=self._bucket, Key=key, UploadId=upload_id
            )
        except (BotoCoreError, ClientError):
            # Do not hide the error that made us stop.
            logger.warning("could not abort the upload of %s", key, exc_info=True)

    async def delete(self, key: str) -> None:
        """Delete a file. It is not an error if there is none."""
        with storage_errors():
            await self._client.delete_object(Bucket=self._bucket, Key=key)

    async def sign_download(self, key: str, *, file_name: str, lifetime: timedelta) -> str:
        """Return a link that downloads this one file until it expires.

        Anybody who has the link can use it, so check access first and never log it. This only
        calculates a signature. It does not contact the storage or check that the file exists.
        """
        # "attachment" makes browsers save the file. Showing it could run scripts in an HTML file.
        # Quoting keeps special characters in the name from changing the header.
        disposition = f"attachment; filename*=UTF-8''{quote(file_name, safe='')}"
        with storage_errors():
            return await self._client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": key,
                    "ResponseContentDisposition": disposition,
                },
                ExpiresIn=int(lifetime.total_seconds()),
            )


@asynccontextmanager
async def open_storage(settings: Settings) -> AsyncIterator[ObjectStorage]:
    """Create the client and always close it. Nothing connects until first use."""
    async with get_session().create_client(
        "s3",
        endpoint_url=settings.s3_endpoint or None,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key.get_secret_value() or None,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value() or None,
        config=AioConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path"},  # MinIO: the bucket is in the path, not the host name
            connect_timeout=3,
            read_timeout=30,
            retries={"total_max_attempts": 3, "mode": "standard"},
        ),
    ) as client:
        yield ObjectStorage(client, settings.s3_bucket)


def get_storage(request: Request) -> ObjectStorage:
    return cast(ObjectStorage, request.app.state.storage)


StorageDep = Annotated[ObjectStorage, Depends(get_storage)]
