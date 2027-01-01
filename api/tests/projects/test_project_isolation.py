"""One organization must never see or change another's projects (needs `make up`)."""

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.exc import IntegrityError, ProgrammingError

from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants, query, run_as_app, run_sql

PROJECT_A = UUID("aaaaaaaa-1111-0000-0000-000000000000")
PROJECT_B = UUID("bbbbbbbb-1111-0000-0000-000000000000")


@pytest.fixture
def both_projects(tenants: Tenants) -> Tenants:
    """A project in each company with the same name, and the company's admin in it."""
    run_sql(
        tenants.admin_url,
        "INSERT INTO projects (id, org_id, name) "  # noqa: S608
        f"VALUES ('{PROJECT_A}', '{tenants.org_a}', 'Website'), "
        f"('{PROJECT_B}', '{tenants.org_b}', 'Website')",
        "INSERT INTO project_members (project_id, user_id, org_id) "
        "SELECT p.id, m.user_id, p.org_id FROM projects p "
        "JOIN memberships m ON m.org_id = p.org_id JOIN roles r ON r.id = m.role_id "
        "WHERE r.name = 'admin'",
    )
    return tenants


@pytest.mark.parametrize("table", ["projects", "project_members"])
def test_queries_without_where_stay_in_the_organization(both_projects: Tenants, table: str) -> None:
    owners = f"SELECT org_id FROM {table}"  # noqa: S608

    assert run_as_app(both_projects.app_url, both_projects.org_a, owners) == [both_projects.org_a]
    assert run_as_app(both_projects.app_url, both_projects.org_b, owners) == [both_projects.org_b]
    assert run_as_app(both_projects.app_url, None, owners) == []


@pytest.mark.parametrize("statement", ["UPDATE projects SET name = 'x'", "DELETE FROM projects"])
def test_changes_without_where_leave_the_other_organization_alone(
    both_projects: Tenants, statement: str
) -> None:
    changed = run_as_app(both_projects.app_url, both_projects.org_a, f"{statement} RETURNING id")

    assert changed == [PROJECT_A]
    left = f"SELECT name FROM projects WHERE id = '{PROJECT_B}'"  # noqa: S608
    assert run_sql(both_projects.admin_url, left) == ["Website"]
    members = f"SELECT count(*) FROM project_members WHERE project_id = '{PROJECT_B}'"  # noqa: S608
    assert run_sql(both_projects.admin_url, members) == [1]


def test_cannot_create_rows_for_another_organization(both_projects: Tenants) -> None:
    org_b = both_projects.org_b
    statements = [
        f"INSERT INTO projects (org_id, name) VALUES ('{org_b}', 'x')",  # noqa: S608
        "INSERT INTO project_members (project_id, user_id, org_id) "  # noqa: S608
        f"SELECT '{PROJECT_B}', user_id, '{org_b}' FROM memberships LIMIT 1",
    ]
    for statement in statements:
        with pytest.raises(ProgrammingError, match="row-level security"):
            run_as_app(both_projects.app_url, both_projects.org_a, statement)


def test_database_refuses_to_mix_organizations(both_projects: Tenants) -> None:
    """Runs as admin, without row-level security, so only the foreign keys protect here."""
    org_a = both_projects.org_a
    hana = "(SELECT id FROM users WHERE name = 'Hana')"  # only in acme-b
    ben = "(SELECT id FROM users WHERE name = 'Ben')"  # only in acme-a
    insert = "INSERT INTO project_members (project_id, user_id, org_id) VALUES "

    with pytest.raises(IntegrityError, match="fk_project_members_user_id_memberships"):
        run_sql(both_projects.admin_url, f"{insert} ('{PROJECT_A}', {hana}, '{org_a}')")
    with pytest.raises(IntegrityError, match="fk_project_members_project_id_projects"):
        run_sql(both_projects.admin_url, f"{insert} ('{PROJECT_B}', {ben}, '{org_a}')")


async def test_another_organizations_project_looks_like_it_does_not_exist(
    both_projects: Tenants, client: AsyncClient, log_in: LogIn
) -> None:
    asha = await log_in("Asha")

    for project_id in (PROJECT_B, uuid4()):
        url = f"/projects/{project_id}"
        answers = [
            await client.get(url),
            await client.patch(url, json={"name": "x"}),
            await client.delete(url),
            await client.get(f"{url}/members"),
            await client.put(f"{url}/members/{asha}"),
            await client.delete(f"{url}/members/{asha}"),
        ]
        assert [answer.status_code for answer in answers] == [404] * 6
        assert {answer.json()["detail"] for answer in answers} == {"Project not found"}


async def test_people_from_another_organization_cannot_be_added(
    both_projects: Tenants, client: AsyncClient, log_in: LogIn
) -> None:
    hana = await log_in("Hana", both_projects.org_b)
    await log_in("Asha")

    for user_id in (hana, uuid4()):
        answer = await client.put(f"/projects/{PROJECT_A}/members/{user_id}")
        assert (answer.status_code, answer.json()["detail"]) == (404, "Member not found")


def test_deleting_an_organization_deletes_only_its_projects(both_projects: Tenants) -> None:
    run_sql(
        both_projects.admin_url,
        f"DELETE FROM organizations WHERE id = '{both_projects.org_a}'",  # noqa: S608
    )

    assert run_sql(both_projects.admin_url, "SELECT id FROM projects") == [PROJECT_B]


async def test_a_person_in_two_organizations_keeps_their_projects_apart(
    both_projects: Tenants, client: AsyncClient, log_in: LogIn
) -> None:
    dana = await log_in("Dana")
    for admin, org_id, project_id in (
        ("Asha", both_projects.org_a, PROJECT_A),
        ("Hana", both_projects.org_b, PROJECT_B),
    ):
        await log_in(admin, org_id)
        added = await client.put(f"/projects/{project_id}/members/{dana}")
        assert added.status_code == 204

    for org_id, project_id in (
        (both_projects.org_a, PROJECT_A),
        (both_projects.org_b, PROJECT_B),
    ):
        await log_in("Dana", org_id)
        assert [p["id"] for p in (await client.get("/projects")).json()] == [str(project_id)]

    await log_in("Asha")
    assert (await client.delete(f"/members/{dana}")).status_code == 204

    left = f"SELECT project_id FROM project_members WHERE user_id = '{dana}'"  # noqa: S608
    assert await query(both_projects.admin_url, left) == [PROJECT_B]
