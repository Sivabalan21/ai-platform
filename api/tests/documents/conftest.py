from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from aiobotocore.session import get_session
from httpx import AsyncClient

from app.core.config import Settings
from tests.auth.conftest import app, client  # noqa: F401  (fixtures used by these tests)
from tests.projects.conftest import LogIn, log_in  # noqa: F401
from tests.tenancy.helpers import Tenants

if TYPE_CHECKING:
    from types_aiobotocore_s3 import S3Client


@dataclass(frozen=True)
class Bucket:
    """Looks at the real bucket, but only at files of the two temporary organizations."""

    s3: "S3Client"
    name: str
    prefixes: tuple[str, str]

    async def files(self) -> list[str]:
        found = []
        for prefix in self.prefixes:
            page = await self.s3.list_objects_v2(Bucket=self.name, Prefix=prefix)
            found += [item["Key"] for item in page.get("Contents", [])]
        return found

    async def unfinished(self) -> list[tuple[str, str]]:
        """Key and upload id of uploads that were started and neither finished nor aborted."""
        page = await self.s3.list_multipart_uploads(Bucket=self.name)
        uploads = [(item["Key"], item["UploadId"]) for item in page.get("Uploads", [])]
        return [upload for upload in uploads if upload[0].startswith(self.prefixes)]

    async def read(self, key: str) -> bytes:
        response = await self.s3.get_object(Bucket=self.name, Key=key)
        async with response["Body"] as body:
            return await body.read()


@pytest.fixture
async def bucket(tenants: Tenants, settings: Settings) -> AsyncIterator[Bucket]:
    """The organizations get new ids in every run, so this never touches your own files."""
    async with get_session().create_client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
    ) as s3:
        bucket = Bucket(s3, settings.s3_bucket, (f"{tenants.org_a}/", f"{tenants.org_b}/"))
        yield bucket
        for key in await bucket.files():
            await s3.delete_object(Bucket=bucket.name, Key=key)
        for key, upload_id in await bucket.unfinished():
            await s3.abort_multipart_upload(Bucket=bucket.name, Key=key, UploadId=upload_id)


@pytest.fixture
async def documents_url(client: AsyncClient, log_in: LogIn, bucket: Bucket) -> str:  # noqa: F811
    """Upload URL of a project with only Ben in it. The client stays logged in as Ben."""
    await log_in("Ben")
    project = (await client.post("/projects", json={"name": "Website"})).json()
    return f"/projects/{project['id']}/documents"


@pytest.fixture
async def document(client: AsyncClient, bucket: Bucket, documents_url: str) -> str:  # noqa: F811
    """URL of a document uploaded by Ben. The client stays logged in as Ben."""
    uploaded = await client.post(documents_url, params={"name": "plan.txt"}, content=b"x")
    return f"/documents/{uploaded.json()['id']}"
