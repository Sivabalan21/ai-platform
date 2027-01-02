"""Signup through the real API and database (needs `make up`)."""

import asyncio

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from app.auth import signup
from app.auth.signup import make_slug
from tests.auth.fake_mailer import mailer_of
from tests.auth.join_helpers import confirm_signup
from tests.tenancy.helpers import query

SIGNUP = {
    "organization_name": "Acme A",
    "name": "Asha",
    "email": "Asha@Example.com",
    "password": "a long test phrase",  # pragma: allowlist secret
}
EMAIL = "asha@example.com"  # the way we store it
TABLES = ("users", "user_credentials", "organizations", "memberships")


async def row_counts(url: str) -> list[str]:
    counts = " UNION ALL ".join(f"SELECT count(*) FROM {table}" for table in TABLES)  # noqa: S608
    return await query(url, counts)


async def finish(client: AsyncClient, **changes: str) -> Response:
    """Sign up and use the link from the email."""
    body = SIGNUP | changes
    response = await client.post("/auth/signup", json=body)
    assert response.status_code == 202, response.text
    return await confirm_signup(client, response.json()["email"], body["password"])


async def test_nothing_exists_before_the_email_is_confirmed(
    client: AsyncClient, migrated_database: str
) -> None:
    response = await client.post("/auth/signup", json=SIGNUP)

    assert (response.status_code, response.json()) == (202, {"email": EMAIL})
    assert await row_counts(migrated_database) == [0, 0, 0, 0]
    token = mailer_of(client).newest_token(EMAIL, "/signup/confirm")
    [row] = await query(migrated_database, "SELECT s::text FROM signup_requests s")
    assert token not in row  # only its hash is stored
    login = {"email": EMAIL, "password": SIGNUP["password"]}
    assert (await client.post("/auth/login", json=login)).status_code == 401


async def test_confirming_creates_an_org_with_its_first_admin(
    client: AsyncClient, migrated_database: str
) -> None:
    response = await finish(client)

    assert response.status_code == 201
    created = response.json()
    member = await query(
        migrated_database,
        "SELECT concat_ws(' ', u.id, o.id, u.email, r.name) FROM memberships m "
        "JOIN users u ON u.id = m.user_id JOIN organizations o ON o.id = m.org_id "
        "JOIN roles r ON r.id = m.role_id",
    )
    assert member == [f"{created['user_id']} {created['organization_id']} {EMAIL} admin"]
    [slug] = await query(migrated_database, "SELECT slug FROM organizations")
    assert slug.startswith("acme-a-")
    # The link works once, and the stored password hash is gone.
    assert (await confirm_signup(client, EMAIL)).status_code == 400
    assert await query(migrated_database, "SELECT count(*) FROM signup_requests") == [0]


async def test_a_click_alone_cannot_create_an_account_for_a_stranger(
    client: AsyncClient, migrated_database: str
) -> None:
    """An attacker signs up with a victim's email. The victim does not know that password."""
    attack = {"password": "chosen by an attacker"}  # pragma: allowlist secret
    await client.post("/auth/signup", json=SIGNUP | attack)

    assert (await confirm_signup(client, EMAIL)).status_code == 401
    assert await row_counts(migrated_database) == [0, 0, 0, 0]

    # The attacker's attempt does not block the real owner either.
    assert (await finish(client)).status_code == 201


async def test_expired_link_is_refused_and_later_deleted(
    client: AsyncClient, migrated_database: str
) -> None:
    await client.post("/auth/signup", json=SIGNUP)
    expire = "UPDATE signup_requests SET expires_at = now() - interval '1 minute'"
    await query(migrated_database, expire)

    assert (await confirm_signup(client, EMAIL)).status_code == 400

    await client.post("/auth/signup", json=SIGNUP | {"email": "ben@example.com"})
    left = await query(migrated_database, "SELECT email FROM signup_requests")
    assert left == ["ben@example.com"]


async def test_failed_email_is_reported_and_can_be_tried_again(client: AsyncClient) -> None:
    mailer_of(client).broken = True
    assert (await client.post("/auth/signup", json=SIGNUP)).status_code == 503

    mailer_of(client).broken = False
    assert (await finish(client)).status_code == 201


async def test_signup_is_off_while_emails_are_not_set_up(
    app: FastAPI, client: AsyncClient, migrated_database: str
) -> None:
    app.state.mailer = None

    assert (await client.post("/auth/signup", json=SIGNUP)).status_code == 503
    assert await query(migrated_database, "SELECT count(*) FROM signup_requests") == [0]


async def test_password_is_stored_as_an_argon2id_hash(
    client: AsyncClient, migrated_database: str
) -> None:
    await finish(client)

    [stored] = await query(migrated_database, "SELECT password_hash FROM user_credentials")
    assert stored.startswith("$argon2id$")
    assert PasswordHasher().verify(stored, SIGNUP["password"])


async def test_existing_email_is_refused_and_nothing_changes(
    client: AsyncClient, migrated_database: str
) -> None:
    await finish(client)
    read_hash = "SELECT password_hash FROM user_credentials"
    before = await query(migrated_database, read_hash)

    takeover = SIGNUP | {"email": "ASHA@example.com", "password": "an attacker's phrase"}
    response = await client.post("/auth/signup", json=takeover)

    assert response.status_code == 409
    assert await query(migrated_database, read_hash) == before
    assert await row_counts(migrated_database) == [1, 1, 1, 1]


async def test_account_created_by_another_way_wins(
    client: AsyncClient, migrated_database: str
) -> None:
    await client.post("/auth/signup", json=SIGNUP)
    add = f"INSERT INTO users (email, name) VALUES ('{EMAIL}', 'Asha')"  # noqa: S608
    await query(migrated_database, add)

    assert (await confirm_signup(client, EMAIL)).status_code == 409
    assert await row_counts(migrated_database) == [1, 0, 0, 0]


async def test_simultaneous_confirmations_create_one_account(
    client: AsyncClient, migrated_database: str
) -> None:
    """With two links for the same email, each clicked twice."""
    tokens = []
    for _ in range(2):
        await client.post("/auth/signup", json=SIGNUP)
        tokens.append(mailer_of(client).newest_token(EMAIL, "/signup/confirm"))
    bodies = [{"token": token, "password": SIGNUP["password"]} for token in tokens * 2]

    responses = await asyncio.gather(
        *(client.post("/auth/confirm-signup", json=body) for body in bodies)
    )

    assert sorted(response.status_code for response in responses) == [201, 400, 400, 400]
    assert await row_counts(migrated_database) == [1, 1, 1, 1]


async def test_failure_in_the_last_step_leaves_nothing_behind(
    client: AsyncClient, migrated_database: str
) -> None:
    await query(migrated_database, "DELETE FROM roles WHERE name = 'admin'")

    assert (await finish(client)).status_code == 500
    assert await row_counts(migrated_database) == [0, 0, 0, 0]


async def test_database_errors_do_not_contain_the_values(
    app: FastAPI, client: AsyncClient, migrated_database: str
) -> None:
    """An unhandled error is written to the server log, so its text must be safe."""
    await query(migrated_database, "DELETE FROM roles WHERE name = 'admin'")
    await client.post("/auth/signup", json=SIGNUP)
    token = mailer_of(client).newest_token(EMAIL, "/signup/confirm")

    with pytest.raises(DBAPIError, match="admin role is missing") as caught:
        await signup.confirm_signup(
            app.state.engine, token=token, password=SecretStr(SIGNUP["password"])
        )

    assert "$argon2id$" not in str(caught.value)
    assert EMAIL not in str(caught.value)


async def test_two_companies_can_have_the_same_name(
    client: AsyncClient, migrated_database: str
) -> None:
    await finish(client)
    await finish(client, email="ben@example.com")

    slugs = await query(migrated_database, "SELECT slug FROM organizations")
    assert len(set(slugs)) == 2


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
