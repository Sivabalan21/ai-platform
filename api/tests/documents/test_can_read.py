"""The rule that decides who can read a document, one case per line (needs `make up`).

Ben uploaded three documents to the project Website, one for each kind of access. Then he left the
project. This is how the others relate to those three documents:

    Asha    the admin, but not in the project and not on any list
    Chen    in the project
    Emil    on the list of all three, although a list counts only when access is "people"
    Divya   in another project
    Goran   on the list of a document in that other project
"""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.documents.access import can_read
from app.documents.models import Document
from app.tenancy.current_org import set_current_org
from tests.tenancy.helpers import Tenants, query, run_sql

CASES = [
    # (access, person, may read it)
    ("organization", "Asha", True),
    ("project", "Chen", True),
    ("project", "Asha", False),
    ("project", "Divya", False),
    ("people", "Emil", True),
    ("people", "Asha", False),
    ("people", "Goran", False),
    ("people", "Ben", True),
    ("project", "Ben", True),  # he uploaded it, so leaving the project changes nothing
    ("project", "Emil", False),  # his place on the list does not count here
    ("people", "Chen", False),  # being in the project does not count here
]


def person(name: str) -> str:
    return f"(SELECT id FROM users WHERE name = '{name}')"  # noqa: S608


@pytest.fixture
def documents(tenants: Tenants) -> Tenants:
    org = tenants.org_a
    run_sql(
        tenants.admin_url,
        f"INSERT INTO projects (org_id, name) VALUES ('{org}', 'Website'), ('{org}', 'Other')",  # noqa: S608
        "INSERT INTO project_members (project_id, user_id, org_id) "  # noqa: S608
        "SELECT p.id, u.id, p.org_id FROM projects p JOIN users u "
        "ON (p.name, u.name) IN (('Website', 'Chen'), ('Other', 'Divya'))",
        "INSERT INTO documents "  # noqa: S608
        "(id, org_id, project_id, name, size_bytes, sha256, mime_type, uploaded_by, access) "
        "SELECT gen_random_uuid(), p.org_id, p.id, p.name || ' ' || a, 1, 'x', 'text/plain', "
        f"{person('Ben')}, a "
        "FROM projects p, unnest(ARRAY['organization', 'project', 'people']) AS a "
        "WHERE p.name = 'Website' OR a = 'people'",
        "INSERT INTO document_readers (document_id, user_id, org_id) "
        "SELECT d.id, u.id, d.org_id FROM documents d JOIN users u "
        "ON u.name = CASE WHEN d.name LIKE 'Website%' THEN 'Emil' ELSE 'Goran' END",
    )
    return tenants


@pytest.mark.parametrize(("access", "name", "expected"), CASES)
async def test_can_read(documents: Tenants, access: str, name: str, expected: bool) -> None:
    [user_id] = await query(documents.admin_url, f"SELECT {person(name)}")  # noqa: S608
    readable = select(Document.name).where(can_read(UUID(str(user_id))))

    engine = create_async_engine(documents.app_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await set_current_org(connection, documents.org_a)
        names = (await connection.scalars(readable)).all()

    assert (f"Website {access}" in names) is expected
