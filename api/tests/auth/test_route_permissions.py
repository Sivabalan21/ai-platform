"""Every route, tried with every role, compared with permissions.yaml (needs `make up`).

A new route is covered without changing this file. It fails until the route requires a permission
or is listed below, so that leaving a route open is always a choice.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import iter_route_contexts
from httpx import AsyncClient

from app.auth.permissions import BriefPermissionCheck, PermissionCheck, load_permission_file
from tests.auth.conftest import LogInAs

# Usable without logging in.
PUBLIC = {
    "GET /health",
    "POST /auth/signup",
    "POST /auth/confirm-signup",
    "POST /auth/confirm-join",
    "POST /auth/login",
    "POST /auth/refresh",
    "POST /auth/logout",
    "POST /auth/accept-invite",
    "POST /auth/join-requests",
    "GET /auth/google/login",
    "GET /auth/google/callback",
    "POST /auth/google/choose-organization",
    "POST /auth/google/link",
    "POST /auth/google/accept-invite",
    # Generated API documentation
    "GET /docs",
    "GET /docs/oauth2-redirect",
    "GET /openapi.json",
    "GET /redoc",
}
# Needs a login but no permission, because it only shows callers their own details.
ANY_MEMBER = {"GET /auth/me"}


@dataclass(frozen=True)
class RouteAccess:
    method: str
    path: str
    permissions: frozenset[str]

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"


def find_permissions(dependant: Dependant | None) -> frozenset[str]:
    """Collect the required permissions, including those of nested dependencies."""
    if dependant is None:
        return frozenset()
    checks = (PermissionCheck, BriefPermissionCheck)
    own = {dependant.call.permission} if isinstance(dependant.call, checks) else set()
    return frozenset(own).union(*(find_permissions(child) for child in dependant.dependencies))


def list_routes(app: FastAPI) -> Iterator[RouteAccess]:
    # app.routes alone is not enough: it hides the routes of included routers.
    for route in iter_route_contexts(app.routes):
        permissions = find_permissions(getattr(route, "dependant", None))
        for method in sorted((route.methods or {"ANY"}) - {"HEAD"}):
            yield RouteAccess(method, str(route.path), permissions)


def unprotected_routes(app: FastAPI) -> set[str]:
    return {route.name for route in list_routes(app) if not route.permissions}


def test_every_route_is_protected_or_listed_as_open(app: FastAPI) -> None:
    assert unprotected_routes(app) == PUBLIC | ANY_MEMBER


def test_a_forgotten_permission_is_noticed(app: FastAPI) -> None:
    """Checks the check: it must see a route that somebody forgot to protect."""

    @app.delete("/projects/{project_id}")
    async def forgotten(project_id: str) -> None: ...

    assert unprotected_routes(app) - PUBLIC - ANY_MEMBER == {"DELETE /projects/{project_id}"}


async def call(client: AsyncClient, route: RouteAccess) -> int:
    """Send no body, so an allowed call stops at 422 instead of changing data."""
    path = re.sub(r"{[^}]+}", str(uuid4()), route.path)
    return (await client.request(route.method, path)).status_code


async def test_every_route_with_every_role(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs
) -> None:
    protected = [route for route in list_routes(app) if route.permissions]
    assert {"GET /members", "POST /invites"} <= {route.name for route in protected}

    expected, actual = {}, {}
    for role, granted in load_permission_file().roles.items():
        await log_in_as(role)
        for route in protected:
            status = await call(client, route)
            assert status != 401, f"{role} is not logged in"
            assert status < 500, f"{route.name} failed for {role}"
            expected[role, route.name] = route.permissions <= set(granted)
            actual[role, route.name] = status != 403

    assert actual == expected


async def test_routes_that_need_a_login_refuse_callers_without_one(
    app: FastAPI, client: AsyncClient
) -> None:
    closed = [route for route in list_routes(app) if route.name not in PUBLIC]

    statuses = {route.name: await call(client, route) for route in closed}

    assert statuses == dict.fromkeys(statuses, 401)
    assert statuses.keys() >= ANY_MEMBER


@pytest.mark.parametrize("role", ["admin", "viewer"])
async def test_any_member_can_use_the_routes_without_a_permission(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs, role: str
) -> None:
    await log_in_as(role)

    for route in list_routes(app):
        if route.name in ANY_MEMBER:
            assert await call(client, route) == 200
