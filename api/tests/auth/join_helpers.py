"""Shared by the tests for asking to join and for answering a request."""

from httpx import AsyncClient, Response

NEW = "nina@example.com"
NEW_PASSWORD = "a long test phrase"  # noqa: S105  # pragma: allowlist secret


async def ask(
    client: AsyncClient, link: str, email: str = NEW, password: str = NEW_PASSWORD
) -> Response:
    body = {"token": link, "email": email, "name": "Nina", "password": password}
    return await client.post("/auth/join-requests", json=body)


async def sign_up(client: AsyncClient, email: str) -> None:
    body = {"organization_name": "Own", "name": "Omar", "email": email, "password": NEW_PASSWORD}
    assert (await client.post("/auth/signup", json=body)).status_code == 201
