"""Shared by the tests for signing up, asking to join and answering a request."""

from httpx import AsyncClient, Response

from tests.auth.fake_mailer import mailer_of

NEW = "nina@example.com"
NEW_PASSWORD = "a long test phrase"  # noqa: S105  # pragma: allowlist secret


async def ask(
    client: AsyncClient, link: str, email: str = NEW, password: str = NEW_PASSWORD
) -> Response:
    """Ask to join, without confirming the email."""
    body = {"token": link, "email": email, "name": "Nina", "password": password}
    return await client.post("/auth/join-requests", json=body)


async def confirm_join(
    client: AsyncClient, email: str = NEW, password: str = NEW_PASSWORD
) -> Response:
    token = mailer_of(client).newest_token(email, "/join/confirm")
    return await client.post("/auth/confirm-join", json={"token": token, "password": password})


async def ask_and_confirm(client: AsyncClient, link: str) -> None:
    assert (await ask(client, link)).status_code == 202
    assert (await confirm_join(client)).status_code == 200


async def confirm_signup(client: AsyncClient, email: str, password: str = NEW_PASSWORD) -> Response:
    """Use the link in the newest email. The email must be written the way we store it."""
    token = mailer_of(client).newest_token(email, "/signup/confirm")
    return await client.post("/auth/confirm-signup", json={"token": token, "password": password})


async def sign_up(
    client: AsyncClient,
    email: str,
    password: str = NEW_PASSWORD,
    *,
    organization: str = "Own",
    name: str = "Omar",
) -> Response:
    """Sign up and confirm the email. Return the answer to the confirmation."""
    body = {"organization_name": organization, "name": name, "email": email, "password": password}
    requested = await client.post("/auth/signup", json=body)
    assert requested.status_code == 202, requested.text
    confirmed = await confirm_signup(client, requested.json()["email"], password)
    assert confirmed.status_code == 201, confirmed.text
    return confirmed
