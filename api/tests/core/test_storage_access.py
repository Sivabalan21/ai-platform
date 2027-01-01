"""Each MinIO user can reach only its own bucket (needs `make up`)."""

import pytest
from aiobotocore.session import get_session
from botocore.exceptions import ClientError

from app.core.config import Settings

# Local-only placeholders from infra/docker-compose.yml
LOGINS = {
    "documents": ("documents_user", "documents_password"),
    "langfuse": ("langfuse_user", "langfuse_password"),
}


@pytest.mark.parametrize(("own", "other"), [("documents", "langfuse"), ("langfuse", "documents")])
async def test_user_cannot_reach_the_other_bucket(settings: Settings, own: str, other: str) -> None:
    user, password = LOGINS[own]
    async with get_session().create_client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=user,
        aws_secret_access_key=password,
    ) as s3:
        await s3.list_objects_v2(Bucket=own, MaxKeys=1)  # the login works

        for attempt in (
            s3.list_objects_v2(Bucket=other),
            s3.get_object(Bucket=other, Key="access-test"),
            s3.put_object(Bucket=other, Key="access-test", Body=b"x"),
            s3.delete_object(Bucket=other, Key="access-test"),
        ):
            with pytest.raises(ClientError, match="AccessDenied"):
                await attempt
