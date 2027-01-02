"""Which access tokens are accepted, through a real protected route (needs `make up`)."""

import base64
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from httpx import AsyncClient, Response

from app.auth.permissions import load_permission_file
from app.auth.tokens import create_access_token
from app.core.config import Settings
from app.tenancy.seed import PASSWORD
from tests.tenancy.helpers import Tenants, query


@pytest.fixture
async def dana(tenants: Tenants) -> UUID:
    """An engineer in acme-a and a viewer in acme-b."""
    [user_id] = await query(
        tenants.admin_url, "SELECT id FROM users WHERE email = 'dana@consultant.test'"
    )
    return UUID(str(user_id))


async def get_me(client: AsyncClient, token: str, **headers: str) -> Response:
    return await client.get("/auth/me", headers={"Authorization": f"Bearer {token}", **headers})


async def test_tenant_and_role_come_from_the_token(
    tenants: Tenants, client: AsyncClient, settings: Settings, dana: UUID
) -> None:
    in_a = create_access_token(settings.secret_key, user_id=dana, org_id=tenants.org_a)
    in_b = create_access_token(settings.secret_key, user_id=dana, org_id=tenants.org_b)

    # The header names the other company and must make no difference.
    first = await get_me(client, in_a, **{"X-Org-Id": str(tenants.org_b)})
    second = await get_me(client, in_b)

    assert first.json() == {
        "user_id": str(dana),
        "email": "dana@consultant.test",
        "name": "Dana",
        "organization_id": str(tenants.org_a),
        "organization_name": "Acme A",
        "role": "engineer",
        "permissions": sorted(load_permission_file().roles["engineer"]),
    }
    assert (second.json()["organization_name"], second.json()["role"]) == ("Acme B", "viewer")
    assert second.json()["permissions"] == ["documents:read", "projects:read"]


async def test_token_from_a_real_login_works(tenants: Tenants, client: AsyncClient) -> None:
    login = {"email": "asha@acme-a.test", "password": PASSWORD}
    tokens = (await client.post("/auth/login", json=login)).json()

    assert (await get_me(client, tokens["access_token"])).json()["name"] == "Asha"
    # A refresh token is only for /auth/refresh.
    assert (await get_me(client, tokens["refresh_token"])).status_code == 401


async def test_forged_or_expired_tokens_are_refused(
    tenants: Tenants, client: AsyncClient, settings: Settings, dana: UUID
) -> None:
    key = settings.secret_key.get_secret_value()
    now = datetime.now(UTC)
    expires_at = now + timedelta(minutes=5)
    good: dict[str, object] = {
        "sub": str(dana),
        "org_id": str(tenants.org_a),
        "iat": now,
        "exp": expires_at,
    }

    def without(claim: str) -> dict[str, object]:
        return {name: value for name, value in good.items() if name != claim}

    # Change the company inside a valid token and keep its old signature.
    header, _, signature = jwt.encode(good, key, algorithm="HS256").split(".")
    edited = {
        "sub": str(dana),
        "org_id": str(tenants.org_b),
        "exp": int(expires_at.timestamp()),
    }
    payload = base64.urlsafe_b64encode(json.dumps(edited).encode()).rstrip(b"=").decode()

    refused = {
        "another key": jwt.encode(good, "x" * 40, algorithm="HS256"),
        "no signature": jwt.encode(good, None, algorithm="none"),
        "another algorithm": jwt.encode(good, key * 2, algorithm="HS512"),
        "edited company": f"{header}.{payload}.{signature}",
        "expired": jwt.encode(good | {"exp": now - timedelta(seconds=30)}, key, algorithm="HS256"),
        "no expiry": jwt.encode(without("exp"), key, algorithm="HS256"),
        "no company": jwt.encode(without("org_id"), key, algorithm="HS256"),
        "company is not an id": jwt.encode(good | {"org_id": "acme-a"}, key, algorithm="HS256"),
        "company is a number": jwt.encode(good | {"org_id": 7}, key, algorithm="HS256"),
        "not a token": "nonsense",
    }

    # Without this, a mistake in the test itself would look like a refusal.
    assert (await get_me(client, jwt.encode(good, key, algorithm="HS256"))).status_code == 200
    statuses = {name: (await get_me(client, token)).status_code for name, token in refused.items()}
    assert statuses == dict.fromkeys(refused, 401)


async def test_small_clock_difference_is_accepted(
    tenants: Tenants, client: AsyncClient, settings: Settings, dana: UUID
) -> None:
    async def status(**times: datetime) -> int:
        claims = {"sub": str(dana), "org_id": str(tenants.org_a), **times}
        key = settings.secret_key.get_secret_value()
        return (await get_me(client, jwt.encode(claims, key, algorithm="HS256"))).status_code

    now = datetime.now(UTC)
    later = now + timedelta(minutes=5)
    assert await status(iat=now + timedelta(seconds=5), exp=later) == 200
    assert await status(iat=now + timedelta(seconds=60), exp=later) == 401
    assert await status(iat=now, exp=now - timedelta(seconds=3)) == 200


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic YTpi"}, {"Authorization": "x"}])
async def test_missing_token_gets_401(client: AsyncClient, headers: dict[str, str]) -> None:
    response = await client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_removed_member_is_refused_before_the_token_expires(
    tenants: Tenants, client: AsyncClient, settings: Settings, dana: UUID
) -> None:
    in_a = create_access_token(settings.secret_key, user_id=dana, org_id=tenants.org_a)
    in_b = create_access_token(settings.secret_key, user_id=dana, org_id=tenants.org_b)
    assert (await get_me(client, in_a)).status_code == 200

    await query(
        tenants.admin_url,
        f"DELETE FROM memberships WHERE user_id = '{dana}' AND org_id = '{tenants.org_a}'",  # noqa: S608
    )

    assert (await get_me(client, in_a)).status_code == 401
    assert (await get_me(client, in_b)).status_code == 200


async def test_role_change_applies_to_the_next_request(
    tenants: Tenants, client: AsyncClient, settings: Settings, dana: UUID
) -> None:
    token = create_access_token(settings.secret_key, user_id=dana, org_id=tenants.org_a)
    assert (await get_me(client, token)).json()["role"] == "engineer"

    await query(
        tenants.admin_url,
        "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'viewer') "  # noqa: S608
        f"WHERE user_id = '{dana}'",
    )

    assert (await get_me(client, token)).json()["role"] == "viewer"


async def test_signed_token_for_an_unknown_user_is_refused(
    tenants: Tenants, client: AsyncClient, settings: Settings
) -> None:
    token = create_access_token(settings.secret_key, user_id=uuid4(), org_id=tenants.org_a)

    assert (await get_me(client, token)).status_code == 401
