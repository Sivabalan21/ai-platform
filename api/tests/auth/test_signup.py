"""Signup through the real API and database (needs `make up`)."""

import asyncio

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from app.auth.signup import make_slug, sign_up
from tests.tenancy.helpers import run_sql

SIGNUP = {
    "organization_name": "Acme A",
    "name": "Asha",
    "email": "Asha@Example.com",
    "password": "a long test phrase",  # pragma: allowlist secret
}
TABLES = ("users", "user_credentials", "organizations", "memberships")


async def query(url: str, *statements: str) -> list[str]:
    """run_sql starts its own event loop, so an async test must call it from a thread."""
    return await asyncio.to_thread(run_sql, url, *statements)


async def row_counts(url: str) -> list[str]:
    counts = " UNION ALL ".join(f"SELECT count(*) FROM {table}" for table in TABLES)  # noqa: S608
    return await query(url, counts)


async def test_creates_an_org_with_its_first_admin(
    client: AsyncClient, migrated_database: str
) -> None:
    response = await client.post("/auth/signup", json=SIGNUP)

    assert response.status_code == 201
    created = response.json()
    assert created["organization_slug"].startswith("acme-a-")
    member = await query(
        migrated_database,
        "SELECT concat_ws(' ', u.id, o.id, u.email, r.name) FROM memberships m "
        "JOIN users u ON u.id = m.user_id JOIN organizations o ON o.id = m.org_id "
        "JOIN roles r ON r.id = m.role_id",
    )
    assert member == [f"{created['user_id']} {created['organization_id']} asha@example.com admin"]


async def test_password_is_stored_as_an_argon2id_hash(
    client: AsyncClient, migrated_database: str
) -> None:
    await client.post("/auth/signup", json=SIGNUP)

    [stored] = await query(migrated_database, "SELECT password_hash FROM user_credentials")
    assert stored.startswith("$argon2id$")
    assert PasswordHasher().verify(stored, SIGNUP["password"])


async def test_existing_email_is_refused_and_nothing_changes(
    client: AsyncClient, migrated_database: str
) -> None:
    await client.post("/auth/signup", json=SIGNUP)
    read_hash = "SELECT password_hash FROM user_credentials"
    before = await query(migrated_database, read_hash)

    takeover = SIGNUP | {"email": "ASHA@example.com", "password": "an attacker's phrase"}
    response = await client.post("/auth/signup", json=takeover)

    assert response.status_code == 409
    assert await query(migrated_database, read_hash) == before
    assert await row_counts(migrated_database) == [1, 1, 1, 1]


async def test_simultaneous_signups_with_one_email_create_one_account(
    client: AsyncClient, migrated_database: str
) -> None:
    responses = await asyncio.gather(*(client.post("/auth/signup", json=SIGNUP) for _ in range(4)))

    assert sorted(response.status_code for response in responses) == [201, 409, 409, 409]
    assert await row_counts(migrated_database) == [1, 1, 1, 1]


async def test_failure_in_the_last_step_leaves_nothing_behind(
    client: AsyncClient, migrated_database: str
) -> None:
    await query(migrated_database, "DELETE FROM roles WHERE name = 'admin'")

    response = await client.post("/auth/signup", json=SIGNUP)

    assert response.status_code == 500
    assert await row_counts(migrated_database) == [0, 0, 0, 0]


async def test_database_errors_do_not_contain_the_values(
    app: FastAPI, migrated_database: str
) -> None:
    """An unhandled error is written to the server log, so its text must be safe."""
    await query(migrated_database, "DELETE FROM roles WHERE name = 'admin'")

    with pytest.raises(DBAPIError, match="admin role is missing") as caught:
        await sign_up(
            app.state.engine,
            org_name="Acme A",
            email="asha@example.com",
            user_name="Asha",
            password=SecretStr(SIGNUP["password"]),
        )

    assert "$argon2id$" not in str(caught.value)
    assert "asha@example.com" not in str(caught.value)


async def test_two_companies_can_have_the_same_name(client: AsyncClient) -> None:
    first = await client.post("/auth/signup", json=SIGNUP)
    second = await client.post("/auth/signup", json=SIGNUP | {"email": "ben@example.com"})

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["organization_slug"] != second.json()["organization_slug"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("password", "too-short"),
        ("password", "x" * 129),
        ("email", "not-an-email"),
        ("name", "   "),
        ("name", "zero\x00byte"),
        ("organization_name", "x" * 101),
    ],
)
async def test_invalid_input_is_refused_without_repeating_it(
    client: AsyncClient, field: str, value: str
) -> None:
    response = await client.post("/auth/signup", json=SIGNUP | {field: value})

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["body", field]]
    assert all(set(error) == {"type", "loc", "msg"} for error in response.json()["detail"])


async def test_missing_field_does_not_echo_the_password(client: AsyncClient) -> None:
    body = {key: value for key, value in SIGNUP.items() if key != "email"}

    response = await client.post("/auth/signup", json=body)

    assert response.status_code == 422
    assert SIGNUP["password"] not in response.text


@pytest.mark.parametrize(
    ("name", "start"), [("Acme A", "acme-a-"), ("  R&D / Labs ", "r-d-labs-"), ("株式会社", "org-")]
)
def test_slug_is_readable_and_safe_in_a_url(name: str, start: str) -> None:
    slug = make_slug(name)

    assert slug.startswith(start)
    assert len(slug) == len(start) + 8
