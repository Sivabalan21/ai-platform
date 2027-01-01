"""Creating, listing and changing projects (needs `make up`)."""

from httpx import AsyncClient

from tests.projects.conftest import LogIn


async def test_create_read_rename_and_delete(client: AsyncClient, log_in: LogIn) -> None:
    ben = await log_in("Ben")

    created = await client.post("/projects", json={"name": "  Website "})
    assert created.status_code == 201
    project = created.json()
    assert (project["name"], project["created_by"]) == ("Website", ben)
    url = f"/projects/{project['id']}"
    assert (await client.get(url)).json() == project

    renamed = await client.patch(url, json={"name": "Shop"})
    assert renamed.json() == {**project, "name": "Shop"}
    assert (await client.get("/projects")).json() == [renamed.json()]

    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404
    assert (await client.delete(url)).status_code == 404


async def test_names_are_unique_and_ignore_case(client: AsyncClient, log_in: LogIn) -> None:
    await log_in("Ben")
    await client.post("/projects", json={"name": "Website"})
    other = (await client.post("/projects", json={"name": "Shop"})).json()

    assert (await client.post("/projects", json={"name": "WEBSITE"})).status_code == 409
    taken = await client.patch(f"/projects/{other['id']}", json={"name": "website"})
    assert taken.status_code == 409
    own = await client.patch(f"/projects/{other['id']}", json={"name": "SHOP"})
    assert own.status_code == 200


async def test_list_is_sorted_and_paged(client: AsyncClient, log_in: LogIn) -> None:
    await log_in("Ben")
    for name in ("beta", "Alpha", "Gamma"):
        await client.post("/projects", json={"name": name})

    async def names(query: str) -> list[str]:
        return [project["name"] for project in (await client.get(f"/projects{query}")).json()]

    assert await names("") == ["Alpha", "beta", "Gamma"]
    assert await names("?limit=1&offset=1") == ["beta"]


async def test_people_outside_a_project_still_see_that_it_exists(
    client: AsyncClient, log_in: LogIn
) -> None:
    await log_in("Ben")
    project = (await client.post("/projects", json={"name": "Website"})).json()
    await log_in("Fatima")  # a viewer

    assert (await client.get("/projects")).json() == [project]
