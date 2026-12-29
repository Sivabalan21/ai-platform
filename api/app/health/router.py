"""GET /health: can this server reach the services it depends on?"""

import logging

from fastapi import APIRouter, Response, status

from app.health.checks import PostgresPing, RedisPing

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health(
    response: Response, ping_postgres: PostgresPing, ping_redis: RedisPing
) -> dict[str, str]:
    """Return 200 when both services answer, or 503 naming the ones that do not."""
    # A ping returns nothing on success and raises on failure. Each has its own try,
    # so a Postgres failure does not skip the Redis check.
    try:
        await ping_postgres()
        postgres_status = "ok"
    except Exception as error:
        logger.warning("postgres health check failed: %s", type(error).__name__)
        postgres_status = "error"

    try:
        await ping_redis()
        redis_status = "ok"
    except Exception as error:
        logger.warning("redis health check failed: %s", type(error).__name__)
        redis_status = "error"

    if postgres_status == "error" or redis_status == "error":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"postgres": postgres_status, "redis": redis_status}
