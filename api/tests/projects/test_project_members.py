"""Who is in a project, and who may change that (needs `make up`)."""

import asyncio

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text

from app.tenancy.current_org import set_current_org
from tests.projects.conftest import LogIn
from tests.tenancy.helpers import Tenants, query, wait_until_blocked


@pytest.fixture
async def project(client: AsyncClient, log_in: LogIn) -> str:
    """URL of a project with only Ben in it. The client stays logged in as Ben."""
    await log_in("Ben")
    return f"/projects/{(await client.post('/projects', json={'name': 'Website'})).json()['id']}"


async def names(client: AsyncClient, project: str) -> list[str]:
    return [member["name"] for member in (await client.get(f"{project}/members")).json()]


async def user_id(tenants: Tenants, name: str) -> str:
    [found] = await query(tenants.admin_url, f"SELECT id FROM users WHERE name = '{name}'")  # noqa: S608
    return str(found)


async def test_add_and_remove(tenants: Tenants, client: AsyncClient, project: str) -> None:
    assert await names(client, project) == ["Ben"]
    fatima = f"{project}/members/{await user_id(tenants, 'Fatima')}"

    assert (await client.put(fatima)).status_code == 204
    assert (await client.put(fatima)).status_code == 204  # again changes nothing
    assert await names(client, project) == ["Ben", "Fatima"]

    assert (await client.delete(fatima)).status_code == 204
    assert (await client.delete(fatima)).status_code == 404
    assert await names(client, project) == ["Ben"]


@pytest.mark.parametrize("outsider", ["Chen", "Asha"])  # an engineer and the admin
async def test_outsiders_cannot_let_themselves_in(
    client: AsyncClient, log_in: LogIn, project: str, outsider: str
) -> None:
    ben = (await client.get(f"{project}/members")).json()[0]["user_id"]
    own_id = await log_in(outsider)

    assert (await client.put(f"{project}/members/{own_id}")).status_code == 403
    assert (await client.delete(f"{project}/members/{ben}")).status_code == 403
    assert await names(client, project) == ["Ben"]


async def test_last_person_has_to_stay(tenants: Tenants, client: AsyncClient, project: str) -> None:
    ben = f"{project}/members/{await user_id(tenants, 'Ben')}"
    assert (await client.delete(ben)).status_code == 409

    await client.put(f"{project}/members/{await user_id(tenants, 'Chen')}")
    assert (await client.delete(ben)).status_code == 204
    assert await names(client, project) == ["Chen"]


async def test_two_people_removing_each_other_leave_one(
    tenants: Tenants, app: FastAPI, client: AsyncClient, project: str
) -> None:
    """Chen's change is held open, so the two overlap every time."""
    ben, chen = await user_id(tenants, "Ben"), await user_id(tenants, "Chen")
    await client.put(f"{project}/members/{chen}")
    project_id = project.removeprefix("/projects/")

    async with app.state.engine.begin() as connection:
        await set_current_org(connection, tenants.org_a)
        await connection.execute(
            text("SELECT id FROM projects WHERE id = :id FOR UPDATE"), {"id": project_id}
        )
        await connection.execute(
            text("DELETE FROM project_members WHERE project_id = :id AND user_id = :ben"),
            {"id": project_id, "ben": ben},
        )
        request = asyncio.create_task(client.delete(f"{project}/members/{chen}"))
        await wait_until_blocked(tenants.admin_url)

    assert (await request).status_code == 403  # Ben is no longer in the project
    assert await names(client, project) == ["Chen"]


async def test_leaving_the_organization_also_leaves_its_projects(
    tenants: Tenants, client: AsyncClient, log_in: LogIn, project: str
) -> None:
    dana = await user_id(tenants, "Dana")
    await client.put(f"{project}/members/{dana}")
    await log_in("Asha")

    assert (await client.delete(f"/members/{dana}")).status_code == 204

    assert await names(client, project) == ["Ben"]
