"""The link for asking to join (needs `make up`)."""

import pytest
from httpx import AsyncClient

from tests.auth.conftest import LogInAs
from tests.tenancy.helpers import ORG_A, ORG_B, run_as_app, run_sql


async def test_link_is_off_until_an_admin_switches_it_on(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    assert (await client.get("/join-link")).json() == {"token": None, "created_at": None}

    created = (await client.post("/join-link")).json()

    assert len(created["token"]) >= 40
    assert (await client.get("/join-link")).json() == created  # it can be copied again


async def test_reset_replaces_the_link_and_delete_switches_it_off(
    client: AsyncClient, log_in_as: LogInAs
) -> None:
    await log_in_as("admin")
    first = (await client.post("/join-link")).json()
    second = (await client.post("/join-link")).json()

    assert first["token"] != second["token"]
    assert first["created_at"] != second["created_at"]
    assert (await client.get("/join-link")).json() == second
    assert [(await client.delete("/join-link")).status_code for _ in range(2)] == [204, 204]
    assert (await client.get("/join-link")).json()["token"] is None


@pytest.mark.usefixtures("two_orgs")
def test_links_are_isolated_between_tenants(migrated_database: str, app_url: str) -> None:
    run_sql(
        migrated_database,
        f"INSERT INTO join_links (org_id, token) VALUES ('{ORG_A}', 'a'), ('{ORG_B}', 'b')",  # noqa: S608
    )

    assert run_as_app(app_url, ORG_A, "SELECT token FROM join_links") == ["a"]
    assert run_as_app(app_url, None, "SELECT token FROM join_links") == []
    assert run_as_app(app_url, ORG_A, "DELETE FROM join_links RETURNING token") == ["a"]
    assert run_sql(migrated_database, "SELECT token FROM join_links") == ["b"]
