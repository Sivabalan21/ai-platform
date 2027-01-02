"""Logging in with Google, played by tests/auth/fake_google.py (needs `make up`)."""

import asyncio
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import pytest
from authlib.integrations.base_client import OAuthError
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.auth.google import clean_name, create_google_client, failure_reason, ticket_key
from app.auth.tokens import hash_token
from app.core.config import Settings
from app.main import create_app
from app.tenancy.seed import PASSWORD
from tests.auth.fake_google import CLIENT_ID, CLIENT_SECRET, FakeGoogle, new_key
from tests.auth.join_helpers import ask
from tests.documents.conftest import Bucket, bucket  # noqa: F401  (a fixture used below)
from tests.tenancy.helpers import Tenants, query, wait_until_blocked

BEN = {"sub": "google-ben", "email": "Ben@acme-a.test", "name": "Ben"}
DANA = {"sub": "google-dana", "email": "dana@consultant.test", "name": "Dana"}
NINA = {"sub": "google-nina", "email": "nina@example.com", "name": "Nina"}  # has no account


@pytest.fixture
def google(app: FastAPI, settings: Settings) -> FakeGoogle:
    fake = FakeGoogle()
    ready = settings.model_copy(
        update={
            "google_client_id": CLIENT_ID,
            "google_client_secret": SecretStr(CLIENT_SECRET),
        }
    )
    transport = httpx2.MockTransport(fake.handle)
    app.state.google = create_google_client(ready, app.state.redis, transport)
    return fake


async def start(client: AsyncClient, *, for_invite: bool = False) -> str:
    """Return the Google URL that the browser is sent to."""
    answer = await client.get("/auth/google/login", params={"for_invite": for_invite})
    assert answer.status_code == 302
    return answer.headers["Location"]


async def log_in(
    client: AsyncClient, google: FakeGoogle, *, for_invite: bool = False, **claims: Any
) -> Response:
    url = await start(client, for_invite=for_invite)
    return await client.get("/auth/google/callback", params=google.approve(url, **claims))


async def next_step(client: AsyncClient, google: FakeGoogle, **claims: Any) -> tuple[str, str]:
    answer = await log_in(client, google, **claims)
    assert answer.status_code == 409
    return answer.json()["detail"]["next"], answer.json()["detail"]["ticket"]


async def link(client: AsyncClient, ticket: str, **changes: Any) -> Response:
    body = {"ticket": ticket, "password": PASSWORD, **changes}
    return await client.post("/auth/google/link", json=body)


async def who(client: AsyncClient, answer: Response) -> tuple[str, str]:
    """Name and organization of the person who was logged in."""
    assert answer.status_code == 200, answer.text
    assert answer.headers["Cache-Control"] == "no-store"
    token = {"Authorization": f"Bearer {answer.json()['access_token']}"}
    me = (await client.get("/auth/me", headers=token)).json()
    return me["name"], me["organization_name"]


async def add_invite(tenants: Tenants, org: str, email: str) -> str:
    """Invite somebody as a viewer and return the secret from the invite."""
    token = f"invite {uuid4()}"
    await query(
        tenants.admin_url,
        "INSERT INTO invites (org_id, email, role_id, token_hash, invited_by, expires_at) "  # noqa: S608
        f"SELECT o.id, '{email}', v.id, '{hash_token(token)}', m.user_id, now() + interval '1 day' "
        "FROM organizations o JOIN memberships m ON m.org_id = o.id "
        "JOIN roles r ON r.id = m.role_id AND r.name = 'admin', roles v "
        f"WHERE o.slug = '{org}' AND v.name = 'viewer'",
    )
    return token


async def count(tenants: Tenants, table: str) -> int:
    [rows] = await query(tenants.admin_url, f"SELECT count(*) FROM {table}")  # noqa: S608
    return int(rows)


async def test_browser_is_sent_to_google_with_all_protections(
    client: AsyncClient, google: FakeGoogle
) -> None:
    url = await start(client)
    asked = parse_qs(urlsplit(url).query)

    assert url.startswith("https://accounts.google.com/")
    assert asked["redirect_uri"] == ["http://localhost:3001/auth/google/callback"]
    assert asked["code_challenge_method"] == ["S256"]
    assert len(asked["state"][0]) >= 30 and len(asked["nonce"][0]) >= 20
    assert CLIENT_SECRET not in url
    assert "code_verifier" not in asked


async def test_linking_needs_the_password_once(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    """Otherwise somebody could sign up with your email, wait until you use Google, and still have
    a working password for your account."""
    step, ticket = await next_step(client, google, **BEN)
    assert step == "enter_password"
    assert await count(tenants, "google_accounts") == 0

    wrong = {"password": "a wrong phrase"}  # pragma: allowlist secret
    assert (await link(client, ticket, **wrong)).status_code == 401
    assert await count(tenants, "google_accounts") == 0
    assert await who(client, await link(client, ticket)) == ("Ben", "Acme A")
    assert (await link(client, ticket)).status_code == 401  # the ticket is used up

    assert await who(client, await log_in(client, google, **BEN)) == ("Ben", "Acme A")


async def test_google_account_is_recognized_by_its_id_not_its_email(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    await link(client, (await next_step(client, google, **BEN))[1])

    renamed = {**BEN, "email": "asha@acme-a.test"}  # the admin's email
    assert await who(client, await log_in(client, google, **renamed)) == ("Ben", "Acme A")

    other_account = {**BEN, "sub": "another-google-account"}
    step, ticket = await next_step(client, google, **other_account)
    assert step == "enter_password"
    assert (await link(client, ticket)).status_code == 409


@pytest.mark.parametrize(
    "claims",
    [
        {"nonce": "from another login"},
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"exp": int(time.time()) - 3600},
    ],
    ids=lambda claims: next(iter(claims)),
)
async def test_token_made_for_something_else_is_refused(
    client: AsyncClient, google: FakeGoogle, claims: dict[str, Any]
) -> None:
    answer = await log_in(client, google, **BEN, **claims)

    assert (answer.status_code, "ticket" in answer.text) == (400, False)


async def test_token_signed_by_somebody_else_is_refused(
    client: AsyncClient, google: FakeGoogle
) -> None:
    google.sign_with = new_key()

    assert (await log_in(client, google, **BEN)).status_code == 400


async def test_answer_must_belong_to_a_login_started_in_this_browser(
    client: AsyncClient, google: FakeGoogle
) -> None:
    """Otherwise an attacker could send you a link that logs you in to their account."""
    attackers_answer = google.approve(await start(client), **BEN)
    attackers_cookies = dict(client.cookies)
    client.cookies.clear()

    callback = "/auth/google/callback"
    assert (await client.get(callback, params=attackers_answer)).status_code == 400
    await start(client)  # having started a login of your own does not help the attacker
    assert (await client.get(callback, params=attackers_answer)).status_code == 400

    client.cookies.clear()
    for name, value in attackers_cookies.items():
        client.cookies.set(name, value)
    assert (await client.get(callback, params=attackers_answer)).status_code == 409  # it is valid
    assert (await client.get(callback, params=attackers_answer)).status_code == 400  # but only once


async def test_cancelled_login_is_refused(client: AsyncClient, google: FakeGoogle) -> None:
    state = google.approve(await start(client))["state"]
    cancelled = {"error": "access_denied", "state": state}

    assert (await client.get("/auth/google/callback", params=cancelled)).status_code == 400
    assert (await client.get("/auth/google/callback")).status_code == 400


async def test_failures_are_logged_without_what_the_url_said(
    client: AsyncClient, google: FakeGoogle, caplog: pytest.LogCaptureFixture
) -> None:
    async def logged(error: str) -> str:
        caplog.clear()
        state = google.approve(await start(client))["state"]
        answer = {"error": error, "error_description": "my secret", "state": state}
        assert (await client.get("/auth/google/callback", params=answer)).status_code == 400
        [message] = [r.getMessage() for r in caplog.records if r.name.startswith("app.")]
        return message

    said = "google login failed: the callback URL said OAuthError"
    assert await logged("access_denied") == f"{said} access_denied"
    assert await logged("made up\nby somebody") == said


async def test_reason_for_a_bad_id_token_is_logged(
    client: AsyncClient, google: FakeGoogle, caplog: pytest.LogCaptureFixture
) -> None:
    await log_in(client, google, **BEN, exp=int(time.time()) - 3600)

    assert "google login failed: InvalidIDTokenError expired_token" in caplog.messages


def test_reason_survives_an_error_that_is_not_text() -> None:
    """Google's answer is JSON, so the error can be anything."""
    assert failure_reason(OAuthError({"code": 400})) == "OAuthError"


@pytest.mark.parametrize("verified", [False, None, "true"])
async def test_email_must_be_verified_by_google(
    client: AsyncClient, google: FakeGoogle, verified: object
) -> None:
    answer = await log_in(client, google, **BEN, email_verified=verified)

    assert (answer.status_code, "ticket" in answer.text) == (403, False)


async def test_new_person_needs_an_invite_and_gets_no_password(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    step, ticket = await next_step(client, google, **NINA)
    assert step == "accept_invite"
    invite = await add_invite(tenants, "acme-a", "nina@example.com")
    users, passwords = await count(tenants, "users"), await count(tenants, "user_credentials")
    body = {"ticket": ticket, "invite_token": invite}

    joined = await client.post("/auth/google/accept-invite", json=body)

    assert await who(client, joined) == ("Nina", "Acme A")
    assert await count(tenants, "users") == users + 1
    assert await count(tenants, "user_credentials") == passwords
    assert await who(client, await log_in(client, google, **NINA)) == ("Nina", "Acme A")
    password_login = {"email": "nina@example.com", "password": PASSWORD}
    assert (await client.post("/auth/login", json=password_login)).status_code == 401


@pytest.mark.parametrize("problem", ["other email", "unknown", "expired", "inviter lost the right"])
async def test_unusable_invite_creates_nothing(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle, problem: str
) -> None:
    email = "somebody@example.com" if problem == "other email" else "nina@example.com"
    invite = await add_invite(tenants, "acme-a", email)
    if problem == "unknown":
        invite = "x"
    if problem == "expired":
        await query(tenants.admin_url, "UPDATE invites SET expires_at = now()")
    if problem == "inviter lost the right":
        await query(
            tenants.admin_url, "DELETE FROM role_permissions WHERE permission = 'members:invite'"
        )
    users = await count(tenants, "users")
    _, ticket = await next_step(client, google, **NINA)

    body = {"ticket": ticket, "invite_token": invite}
    answer = await client.post("/auth/google/accept-invite", json=body)

    assert answer.status_code == 400
    assert await count(tenants, "users") == users
    assert await count(tenants, "google_accounts") == 0


async def test_invited_person_with_an_account_has_to_link_it_first(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    invite = await add_invite(tenants, "acme-b", "ben@acme-a.test")
    _, ticket = await next_step(client, google, **BEN)
    body = {"ticket": ticket, "invite_token": invite}

    answer = await client.post("/auth/google/accept-invite", json=body)

    assert (answer.status_code, answer.json()["detail"]["next"]) == (409, "enter_password")
    assert await count(tenants, "google_accounts") == 0


async def test_linked_person_can_accept_another_invite(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    await link(client, (await next_step(client, google, **BEN))[1])
    invite = await add_invite(tenants, "acme-b", "ben@acme-a.test")

    step, ticket = await next_step(client, google, for_invite=True, **BEN)
    assert step == "accept_invite"
    body = {"ticket": ticket, "invite_token": invite}
    joined = await client.post("/auth/google/accept-invite", json=body)

    assert await who(client, joined) == ("Ben", "Acme B")


async def test_each_tab_keeps_its_own_purpose(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    await link(client, (await next_step(client, google, **BEN))[1])
    invite_tab = await start(client, for_invite=True)
    login_tab = await start(client)

    callback = "/auth/google/callback"
    invited = await client.get(callback, params=google.approve(invite_tab, **BEN))
    logged_in = await client.get(callback, params=google.approve(login_tab, **BEN))

    assert invited.json()["detail"]["next"] == "accept_invite"
    assert await who(client, logged_in) == ("Ben", "Acme A")


async def test_purpose_of_a_login_cannot_be_changed(
    client: AsyncClient, google: FakeGoogle
) -> None:
    answer = google.approve(await start(client), **BEN)
    changed = {**answer, "state": f"invite.{answer['state']}"}

    callback = "/auth/google/callback"
    assert (await client.get(callback, params=changed)).status_code == 400
    assert (await client.get(callback, params=answer)).status_code == 409  # unchanged, it works


async def test_google_user_from_joining_to_removal_and_back(
    tenants: Tenants,
    client: AsyncClient,
    google: FakeGoogle,
    bucket: Bucket,  # noqa: F811  (deletes the uploaded file afterwards)
) -> None:
    """A person without a password is a normal member, and a new invite works after removal."""

    async def join() -> dict[str, str]:
        step, ticket = await next_step(client, google, **NINA)
        assert step == "accept_invite"
        invite = await add_invite(tenants, "acme-a", "nina@example.com")
        body = {"ticket": ticket, "invite_token": invite}
        joined = await client.post("/auth/google/accept-invite", json=body)
        assert joined.status_code == 200, joined.text
        return {"Authorization": f"Bearer {joined.json()['access_token']}"}

    async def admin() -> dict[str, str]:
        login = {"email": "asha@acme-a.test", "password": PASSWORD}
        token = (await client.post("/auth/login", json=login)).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    nina, asha = await join(), await admin()
    user_id = (await client.get("/auth/me", headers=nina)).json()["user_id"]
    project = (await client.post("/projects", json={"name": "Website"}, headers=asha)).json()
    members = f"/projects/{project['id']}/members"
    added = await client.put(f"{members}/{user_id}", headers=asha)
    assert added.is_success, added.text
    uploaded = await client.post(
        f"/projects/{project['id']}/documents",
        params={"name": "plan.txt"},
        content=b"x",
        headers=asha,
    )
    document = f"/documents/{uploaded.json()['id']}"
    assert (await client.get(document, headers=nina)).status_code == 200

    removed = await client.delete(f"/members/{user_id}", headers=asha)
    assert removed.is_success, removed.text
    assert (await client.get(document, headers=nina)).status_code == 401

    back = await join()
    assert (await client.get("/auth/me", headers=back)).json()["user_id"] == user_id
    # Coming back to the organization does not bring back the old projects.
    assert (await client.get(document, headers=back)).status_code in {403, 404}


async def test_removed_person_who_links_google_needs_an_invite(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    await query(
        tenants.admin_url,
        "DELETE FROM memberships WHERE user_id = "
        "(SELECT id FROM users WHERE email = 'ben@acme-a.test')",
    )
    _, ticket = await next_step(client, google, **BEN)

    chosen = await link(client, ticket, organization_id=str(tenants.org_a))
    answer = await link(client, ticket)

    assert chosen.status_code == 403
    assert (answer.status_code, answer.json()["detail"]["next"]) == (409, "accept_invite")


async def test_person_in_two_organizations_chooses(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    _, ticket = await next_step(client, google, **DANA)
    undecided = await link(client, ticket)
    assert undecided.json()["detail"]["next"] == "choose_organization"

    answer = (await log_in(client, google, **DANA)).json()["detail"]
    assert [item["name"] for item in answer["organizations"]] == ["Acme A", "Acme B"]
    body = {"ticket": answer["ticket"], "organization_id": str(tenants.org_b)}
    choose = "/auth/google/choose-organization"
    assert await who(client, await client.post(choose, json=body)) == ("Dana", "Acme B")
    assert (await client.post(choose, json=body)).status_code == 401  # used up


async def test_choosing_gives_no_access_without_a_link_or_membership(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    choose = "/auth/google/choose-organization"
    _, ticket = await next_step(client, google, **BEN)
    body = {"ticket": ticket, "organization_id": str(tenants.org_a)}
    assert (await client.post(choose, json=body)).status_code == 401  # not linked yet

    other = await link(client, ticket, organization_id=str(tenants.org_b))
    assert other.status_code == 403


async def test_tickets_expire_and_are_stored_only_as_a_hash(
    tenants: Tenants, app: FastAPI, client: AsyncClient, google: FakeGoogle
) -> None:
    _, ticket = await next_step(client, google, **BEN)

    assert ticket not in ticket_key(ticket)
    assert 0 < await app.state.redis.ttl(ticket_key(ticket)) <= 600
    await app.state.redis.delete(ticket_key(ticket))
    assert (await link(client, ticket)).status_code == 401


async def test_says_when_google_is_down_or_not_set_up(
    app: FastAPI, client: AsyncClient, google: FakeGoogle
) -> None:
    google.down = True
    assert (await client.get("/auth/google/login")).status_code == 503

    app.state.google = None
    for path in ("login", "callback"):
        assert (await client.get(f"/auth/google/{path}")).status_code == 503


@pytest.mark.parametrize("problem", ["down", "sends_html"])
@pytest.mark.parametrize("moment", ["login", "callback"])
async def test_trouble_at_google_gives_503(
    app: FastAPI, client: AsyncClient, google: FakeGoogle, problem: str, moment: str
) -> None:
    answer = google.approve(await start(client), **BEN) if moment == "callback" else {}
    setattr(google, problem, True)
    if moment == "login":
        # Forget what Google said about itself, as after a restart.
        app.state.google.server_metadata.pop("_loaded_at", None)

    response = await client.get(f"/auth/google/{moment}", params=answer)

    assert response.status_code == 503


async def test_callback_without_a_code_is_refused(client: AsyncClient, google: FakeGoogle) -> None:
    state = google.approve(await start(client))["state"]

    response = await client.get("/auth/google/callback", params={"state": state})

    assert response.status_code == 400


async def test_one_ticket_gives_one_login(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    await link(client, (await next_step(client, google, **DANA))[1])
    _, ticket = await next_step(client, google, **DANA)
    body = {"ticket": ticket, "organization_id": str(tenants.org_a)}

    choose = "/auth/google/choose-organization"
    answers = await asyncio.gather(*(client.post(choose, json=body) for _ in range(5)))

    assert sorted(answer.status_code for answer in answers) == [200, 401, 401, 401, 401]


async def test_accepting_waits_for_the_invite_before_creating_a_user(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    """Approving a join request locks the invite and then creates the user. In another order the
    two would wait for each other."""
    invite = await add_invite(tenants, "acme-a", "nina@example.com")
    _, ticket = await next_step(client, google, **NINA)
    body = {"ticket": ticket, "invite_token": invite}
    engine = create_async_engine(tenants.admin_url, poolclass=NullPool)

    async with engine.connect() as connection:
        await connection.execute(text("SET lock_timeout = '3s'"))
        await connection.execute(text("SELECT 1 FROM invites FOR UPDATE"))
        request = asyncio.create_task(client.post("/auth/google/accept-invite", json=body))
        await wait_until_blocked(tenants.admin_url)
        # Fails if the waiting request has already added this email.
        await connection.execute(
            text("INSERT INTO users (email, name) VALUES ('nina@example.com', 'Nina')")
        )
        await connection.rollback()

    assert await who(client, await request) == ("Nina", "Acme A")


async def test_password_routes_cannot_take_over_an_account_without_a_password(
    tenants: Tenants, client: AsyncClient, google: FakeGoogle
) -> None:
    invite = await add_invite(tenants, "acme-a", "nina@example.com")
    _, ticket = await next_step(client, google, **NINA)
    body = {"ticket": ticket, "invite_token": invite}
    joined = await client.post("/auth/google/accept-invite", json=body)
    nina = {"name": "Nina", "password": "chosen by an attacker"}  # pragma: allowlist secret
    passwords = await count(tenants, "user_credentials")

    sign_up = {"organization_name": "Own", "email": "nina@example.com", **nina}
    assert (await client.post("/auth/signup", json=sign_up)).status_code == 409

    second = await add_invite(tenants, "acme-b", "nina@example.com")
    accepted = await client.post("/auth/accept-invite", json={"token": second, **nina})
    assert accepted.status_code == 400

    login = {"email": "hana@acme-b.test", "password": PASSWORD}
    hana = (await client.post("/auth/login", json=login)).json()["access_token"]
    admin = {"Authorization": f"Bearer {hana}"}
    join_link = (await client.post("/join-link", headers=admin)).json()["token"]
    await ask(client, join_link, "nina@example.com")
    [waiting] = (await client.get("/join-requests", headers=admin)).json()
    approved = await client.post(
        f"/join-requests/{waiting['id']}/approve", json={"role": "viewer"}, headers=admin
    )
    assert approved.status_code == 409

    assert await count(tenants, "user_credentials") == passwords
    assert await who(client, joined) == ("Nina", "Acme A")


@pytest.mark.parametrize(("app_env", "secure"), [("local", False), ("production", True)])
async def test_cookie_is_limited(
    app: FastAPI, google: FakeGoogle, settings: Settings, app_env: str, secure: bool
) -> None:
    other = create_app(settings.model_copy(update={"app_env": app_env}))
    other.state.google = app.state.google
    other.state.redis = app.state.redis
    async with AsyncClient(transport=ASGITransport(other), base_url="https://test") as client:
        cookie = (await client.get("/auth/google/login")).headers["Set-Cookie"].lower()

    for part in ("google_login=", "path=/auth/google;", "max-age=600", "httponly", "samesite=lax"):
        assert part in cookie
    assert ("secure" in cookie) is secure


def test_login_is_off_without_settings(settings: Settings, app: FastAPI) -> None:
    empty = settings.model_copy(
        update={"google_client_id": "", "google_client_secret": SecretStr("")}
    )

    assert create_google_client(empty, app.state.redis) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Nina", "Nina"),
        (None, "nina"),
        ("", "nina"),
        ("N\x00i\nna", "Nina"),
        ("x" * 200, "x" * 100),
    ],
)
def test_name_from_google_is_cleaned(name: object, expected: str) -> None:
    assert clean_name(name, "nina@example.com") == expected
