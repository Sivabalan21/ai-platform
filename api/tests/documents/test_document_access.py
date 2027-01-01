"""Listing documents and choosing who can read them (needs `make up`)."""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from tests.documents.conftest import Bucket
from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants, query


@pytest.fixture
async def document(client: AsyncClient, bucket: Bucket, documents_url: str) -> str:
    """URL of a document uploaded by Ben. The client stays logged in as Ben."""
    uploaded = await client.post(documents_url, params={"name": "plan.txt"}, content=b"x")
    return f"/documents/{uploaded.json()['id']}"


async def visible(client: AsyncClient, document: str) -> tuple[int, int]:
    """Status of opening the document, and how many documents the list has."""
    return (await client.get(document)).status_code, len((await client.get("/documents")).json())


async def test_new_document_is_for_the_project(
    client: AsyncClient, log_in: LogIn, documents_url: str, document: str
) -> None:
    opened = (await client.get(document)).json()
    assert (opened["name"], opened["access"]) == ("plan.txt", "project")
    assert (await client.get("/documents")).json() == [opened]

    chen = await log_in("Chen")
    assert await visible(client, document) == (403, 0)

    await log_in("Ben")
    await client.put(f"{documents_url.removesuffix('/documents')}/members/{chen}")
    await log_in("Chen")
    assert await visible(client, document) == (200, 1)


async def test_access_changes_apply_at_once(
    client: AsyncClient, log_in: LogIn, document: str
) -> None:
    fatima = await log_in("Fatima")
    assert await visible(client, document) == (403, 0)

    for body, expected in (
        ({"access": "people", "user_ids": [fatima]}, (200, 1)),
        ({"access": "people"}, (403, 0)),  # only the uploader
        ({"access": "organization"}, (200, 1)),
        ({"access": "project"}, (403, 0)),
    ):
        await log_in("Ben")
        assert (await client.put(f"{document}/access", json=body)).status_code == 200
        saved = (await client.get(f"{document}/access")).json()
        assert saved == {"user_ids": [], **body}
        assert await visible(client, document) == (200, 1)
        await log_in("Fatima")
        assert await visible(client, document) == expected


async def test_list_can_be_limited_to_a_project(
    client: AsyncClient, documents_url: str, document: str
) -> None:
    project_id = documents_url.split("/")[2]

    own = await client.get("/documents", params={"project_id": project_id})
    other = await client.get("/documents", params={"project_id": str(uuid4())})

    assert (len(own.json()), len(other.json())) == (1, 0)


@pytest.mark.parametrize("name", ["Asha", "Chen"])  # the admin, and somebody who can read it
async def test_only_the_uploader_manages_access(
    client: AsyncClient, log_in: LogIn, document: str, name: str
) -> None:
    await client.put(f"{document}/access", json={"access": "organization"})
    await log_in(name)

    assert (await client.get(f"{document}/access")).status_code == 403
    changed = await client.put(f"{document}/access", json={"access": "people"})
    assert changed.status_code == 403


async def test_list_of_people_needs_the_matching_access(client: AsyncClient, document: str) -> None:
    body = {"access": "organization", "user_ids": [str(uuid4())]}

    assert (await client.put(f"{document}/access", json=body)).status_code == 422


async def test_people_from_another_organization_cannot_be_listed(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, document: str
) -> None:
    hana = await log_in("Hana", tenants.org_b)
    chen = await log_in("Chen")
    await log_in("Ben")

    for stranger in (hana, str(uuid4())):
        body = {"access": "people", "user_ids": [chen, stranger]}
        assert (await client.put(f"{document}/access", json=body)).status_code == 422
    # The refused change left nothing behind.
    unchanged = {"access": "project", "user_ids": []}
    assert (await client.get(f"{document}/access")).json() == unchanged


async def test_another_organizations_document_looks_like_it_does_not_exist(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, document: str
) -> None:
    await client.put(f"{document}/access", json={"access": "organization"})
    await log_in("Hana", tenants.org_b)

    assert (await client.get("/documents")).json() == []
    for url in (document, f"/documents/{uuid4()}"):
        answers = [
            await client.get(url),
            await client.get(f"{url}/access"),
            await client.put(f"{url}/access", json={"access": "people"}),
        ]
        assert [answer.status_code for answer in answers] == [404] * 3
        assert {answer.json()["detail"] for answer in answers} == {"Document not found"}


async def test_leaving_the_organization_removes_somebody_from_every_list(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, document: str
) -> None:
    dana = await log_in("Dana")
    await log_in("Ben")
    await client.put(f"{document}/access", json={"access": "people", "user_ids": [dana]})
    await log_in("Asha")

    assert (await client.delete(f"/members/{dana}")).status_code == 204

    assert await query(tenants.admin_url, "SELECT count(*) FROM document_readers") == [0]
