"""Login through the real API and database, with the sample companies (needs `make up`)."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient, Response
from pydantic import SecretStr

from app.auth import login as login_module
from app.auth.tokens import hash_token
from app.core.config import Settings
from app.tenancy.seed import PASSWORD
from tests.tenancy.helpers import ALLOW_NO_ADMIN, Tenants, query

ASHA = "asha@acme-a.test"
DANA = "dana@consultant.test"  # belongs to both companies
WRONG = "not the right phrase"


async def log_in(client: AsyncClient, email: str, **changes: object) -> Response:
    return await client.post("/auth/login", json={"email": email, "password": PASSWORD, **changes})


async def test_access_token_names_the_user_and_org_for_15_minutes(
    tenants: Tenants, client: AsyncClient, settings: Settings
) -> None:
    response = await log_in(client, "  Asha@ACME-A.test ")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (body["token_type"], body["expires_in"]) == ("bearer", 900)
    claims = jwt.decode(
        body["access_token"], settings.secret_key.get_secret_value(), algorithms=["HS256"]
    )
    [asha] = await query(tenants.admin_url, f"SELECT id FROM users WHERE email = '{ASHA}'")  # noqa: S608
    assert set(claims) == {"sub", "org_id", "iat", "exp"}
    assert (claims["sub"], claims["org_id"]) == (str(asha), str(tenants.org_a))
    assert claims["exp"] - claims["iat"] == 900


async def test_refresh_token_is_stored_only_as_a_hash(
    tenants: Tenants, client: AsyncClient
) -> None:
    token = (await log_in(client, ASHA)).json()["refresh_token"]

    [row] = await query(
        tenants.admin_url,
        "SELECT t::text || f::text FROM refresh_tokens t "
        "JOIN refresh_token_families f ON f.id = t.family_id",
    )
    assert hash_token(token) in row
    assert token not in row
    [expires_at] = await query(tenants.admin_url, "SELECT expires_at FROM refresh_token_families")
    remaining = datetime.fromisoformat(str(expires_at)) - datetime.now(UTC)
    assert timedelta(days=29, hours=23) < remaining <= timedelta(days=30)


async def test_each_login_starts_its_own_family(tenants: Tenants, client: AsyncClient) -> None:
    first = await log_in(client, ASHA)
    second = await log_in(client, ASHA)

    assert first.json()["refresh_token"] != second.json()["refresh_token"]
    families = "SELECT count(DISTINCT family_id) FROM refresh_tokens"
    assert await query(tenants.admin_url, families) == [2]


async def test_wrong_email_and_wrong_password_look_the_same(
    tenants: Tenants, client: AsyncClient
) -> None:
    wrong_password = await log_in(client, ASHA, password=WRONG)
    wrong_email = await log_in(client, "nobody@acme-a.test")

    assert wrong_password.status_code == wrong_email.status_code == 401
    assert wrong_password.json() == wrong_email.json()
    assert await query(tenants.admin_url, "SELECT count(*) FROM refresh_tokens") == [0]


async def test_unknown_email_does_the_same_slow_work(
    tenants: Tenants, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Checked by counting, because a test that measures time would sometimes fail."""
    hashed: list[SecretStr] = []

    async def record(password: SecretStr) -> str:
        hashed.append(password)
        return "unused"

    monkeypatch.setattr(login_module, "hash_password", record)

    assert (await log_in(client, "nobody@acme-a.test")).status_code == 401
    assert len(hashed) == 1


async def test_person_in_two_orgs_must_choose(tenants: Tenants, client: AsyncClient) -> None:
    undecided = await log_in(client, DANA)

    assert undecided.status_code == 409
    assert undecided.json()["detail"]["organizations"] == [
        {"id": str(tenants.org_a), "name": "Acme A"},
        {"id": str(tenants.org_b), "name": "Acme B"},
    ]
    for org_id in (tenants.org_a, tenants.org_b):
        chosen = await log_in(client, DANA, organization_id=str(org_id))
        assert chosen.status_code == 200
        assert chosen.json()["organization_id"] == str(org_id)


async def test_organizations_are_not_listed_without_the_password(
    tenants: Tenants, client: AsyncClient
) -> None:
    response = await log_in(client, DANA, password=WRONG)

    assert response.status_code == 401
    assert "Acme" not in response.text


async def test_cannot_log_in_to_an_org_without_membership(
    tenants: Tenants, client: AsyncClient
) -> None:
    other_org = await log_in(client, ASHA, organization_id=str(tenants.org_b))
    await query(tenants.admin_url, ALLOW_NO_ADMIN, "DELETE FROM memberships")
    no_org_left = await log_in(client, ASHA)

    assert (other_org.status_code, no_org_left.status_code) == (403, 403)
    assert await query(tenants.admin_url, "SELECT count(*) FROM refresh_tokens") == [0]


async def test_removing_a_member_deletes_only_their_logins_in_that_org(
    tenants: Tenants, client: AsyncClient
) -> None:
    for org_id in (tenants.org_a, tenants.org_b):
        await log_in(client, DANA, organization_id=str(org_id))

    await query(
        tenants.admin_url,
        ALLOW_NO_ADMIN,
        f"DELETE FROM memberships WHERE org_id = '{tenants.org_a}'",  # noqa: S608
    )  # noqa: S608

    assert await query(tenants.admin_url, "SELECT org_id FROM refresh_tokens") == [tenants.org_b]


async def test_new_admin_can_log_in_after_signup(client: AsyncClient) -> None:
    account = {
        "email": "asha@example.com",
        "password": "a long test phrase",  # pragma: allowlist secret
    }
    created = await client.post(
        "/auth/signup", json={"organization_name": "Acme", "name": "Asha", **account}
    )

    response = await client.post("/auth/login", json=account)

    assert response.status_code == 200
    assert response.json()["organization_id"] == created.json()["organization_id"]


@pytest.mark.parametrize("path", ["/auth/login", "/auth/signup"])
async def test_unknown_field_is_refused_by_name(client: AsyncClient, path: str) -> None:
    response = await client.post(path, json={"organisation_id": "misspelled"})

    assert response.status_code == 422
    errors = {(error["loc"][-1], error["type"]) for error in response.json()["detail"]}
    assert ("organisation_id", "extra_forbidden") in errors


@pytest.mark.parametrize(
    "email", ["jose\u0301@example.com", "asha@xn--bcher-kva.example", "Asha <asha@example.com>"]
)
async def test_can_log_in_with_the_email_typed_at_signup(client: AsyncClient, email: str) -> None:
    """Signup rewrites these before storing them, so login must do the same."""
    account = {"email": email, "password": WRONG}
    created = await client.post(
        "/auth/signup", json={"organization_name": "Acme", "name": "Asha", **account}
    )
    assert created.status_code == 201, created.text

    assert (await client.post("/auth/login", json=account)).status_code == 200


@pytest.mark.parametrize(
    ("path", "field"),
    [
        ("/auth/signup", "password"),
        ("/auth/login", "password"),
        ("/auth/refresh", "refresh_token"),
        ("/auth/logout", "refresh_token"),
        ("/auth/accept-invite", "token"),
        ("/auth/accept-invite", "password"),
    ],
)
async def test_text_that_cannot_be_encoded_is_refused(
    client: AsyncClient, path: str, field: str
) -> None:
    broken = "\\ud800" * 12  # half of a character pair, valid in JSON but not in UTF-8
    response = await client.post(
        path,
        content=f'{{"{field}": "{broken}"}}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert ["body", field] in [error["loc"] for error in response.json()["detail"]]


async def test_upper_and_lower_case_accents_are_one_account(client: AsyncClient) -> None:
    signup = {"organization_name": "Acme", "name": "Jan", "password": WRONG}
    capital, small = "J\u030c@example.com", "\u01f0@example.com"

    first = await client.post("/auth/signup", json={"email": capital, **signup})
    second = await client.post("/auth/signup", json={"email": small, **signup})
    login = await client.post("/auth/login", json={"email": small, "password": WRONG})

    assert (first.status_code, second.status_code, login.status_code) == (201, 409, 200)
