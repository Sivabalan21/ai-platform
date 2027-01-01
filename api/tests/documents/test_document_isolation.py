"""One organization must never see or change another's documents (needs `make up`)."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError, ProgrammingError

from tests.documents.conftest import Bucket
from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants, run_as_app, run_sql

INSERT = (
    "INSERT INTO documents (id, org_id, project_id, name, size_bytes, sha256, mime_type) "
    "SELECT gen_random_uuid(), {org}, p.id, 'a.txt', 1, 'x', 'text/plain' FROM projects p "
)


@pytest.fixture
def both_documents(tenants: Tenants) -> Tenants:
    """One project with one document in each company."""
    run_sql(
        tenants.admin_url,
        "INSERT INTO projects (org_id, name) SELECT id, 'Website' FROM organizations",
        INSERT.format(org="p.org_id"),
    )
    return tenants


def test_queries_without_where_stay_in_the_organization(both_documents: Tenants) -> None:
    owners = "SELECT org_id FROM documents"

    for org_id in (both_documents.org_a, both_documents.org_b):
        assert run_as_app(both_documents.app_url, org_id, owners) == [org_id]
    assert run_as_app(both_documents.app_url, None, owners) == []


def test_cannot_add_a_document_to_another_organization(both_documents: Tenants) -> None:
    org_a, org_b = both_documents.org_a, both_documents.org_b

    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(both_documents.app_url, org_a, INSERT.format(org=f"'{org_b}'"))

    # As admin there is no row-level security, so only the foreign key protects here.
    other_project = INSERT.format(org=f"'{org_a}'") + f"WHERE p.org_id = '{org_b}'"
    with pytest.raises(IntegrityError, match="fk_documents_project_id_projects"):
        run_sql(both_documents.admin_url, other_project)


def test_deleting_an_organization_deletes_only_its_documents(both_documents: Tenants) -> None:
    run_sql(
        both_documents.admin_url,
        f"DELETE FROM organizations WHERE id = '{both_documents.org_a}'",  # noqa: S608
    )

    left = run_sql(both_documents.admin_url, "SELECT org_id FROM documents")
    assert left == [both_documents.org_b]


async def test_another_organizations_project_looks_like_it_does_not_exist(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, bucket: Bucket, documents_url: str
) -> None:
    await log_in("Hana", tenants.org_b)

    for url in (documents_url, f"/projects/{uuid4()}/documents"):
        response = await client.post(url, params={"name": "a"}, content=b"x")
        assert (response.status_code, response.json()["detail"]) == (404, "Project not found")
    assert await bucket.files() == []


def test_lists_of_readers_stay_in_the_organization(both_documents: Tenants) -> None:
    insert = (
        "INSERT INTO document_readers (document_id, user_id, org_id) "
        "SELECT d.id, m.user_id, {org} FROM documents d "
        "JOIN memberships m ON m.org_id = d.org_id JOIN roles r ON r.id = m.role_id "
        "WHERE r.name = 'admin'"
    )
    run_sql(both_documents.admin_url, insert.format(org="d.org_id"))
    owners = "SELECT org_id FROM document_readers"
    org_a, org_b = both_documents.org_a, both_documents.org_b

    for org_id in (org_a, org_b):
        assert run_as_app(both_documents.app_url, org_id, owners) == [org_id]
    assert run_as_app(both_documents.app_url, None, owners) == []
    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(both_documents.app_url, org_a, insert.format(org=f"'{org_b}'"))
    # As admin there is no row-level security, so only the foreign keys protect here.
    with pytest.raises(IntegrityError, match="fk_document_readers"):
        run_sql(
            both_documents.admin_url,
            "DELETE FROM document_readers",
            insert.format(org=f"'{org_a}'"),
        )
