import pytest
from httpx import ASGITransport, AsyncClient, Response

from app.core.config import Settings
from app.health.checks import Ping, get_postgres_ping, get_redis_ping
from app.main import create_app


def fake_ping(*, works: bool) -> Ping:
    async def ping() -> None:
        if not works:
            raise ConnectionError("private-host refused the connection")

    return ping


async def get_health(settings: Settings, *, postgres: bool, redis: bool) -> Response:
    """Call /health with fake dependencies, so no real service is needed."""
    app = create_app(settings)
    app.dependency_overrides[get_postgres_ping] = lambda: fake_ping(works=postgres)
    app.dependency_overrides[get_redis_ping] = lambda: fake_ping(works=redis)
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        return await client.get("/health")


async def test_returns_200_when_everything_works(settings: Settings) -> None:
    response = await get_health(settings, postgres=True, redis=True)

    assert response.status_code == 200
    assert response.json() == {"postgres": "ok", "redis": "ok"}


async def test_real_app_reaches_the_real_services(settings: Settings) -> None:
    """No fakes: covers startup, the shared connections and both checks (needs `make up`)."""
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://test") as client,
    ):
        response = await client.get("/health")

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("postgres", "redis", "expected"),
    [
        (True, False, {"postgres": "ok", "redis": "error"}),
        (False, True, {"postgres": "error", "redis": "ok"}),
        (False, False, {"postgres": "error", "redis": "error"}),
    ],
)
async def test_returns_503_and_names_what_failed(
    settings: Settings, postgres: bool, redis: bool, expected: dict[str, str]
) -> None:
    response = await get_health(settings, postgres=postgres, redis=redis)

    assert response.status_code == 503
    assert response.json() == expected
