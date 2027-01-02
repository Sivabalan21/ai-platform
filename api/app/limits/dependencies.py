"""Rate limits for routes that do not call a model."""

import logging
from ipaddress import IPv6Address, ip_address

from fastapi import Depends, HTTPException, Request, status

from app.auth.context import AuthDep
from app.core.dependencies import RedisDep, SettingsDep
from app.limits.buckets import Buckets, LimitsUnavailableError, RateLimitedError, Take

logger = logging.getLogger(__name__)


def too_many_requests(error: RateLimitedError) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        f"Too many requests. Try again in {error.retry_after} seconds",
        headers={"Retry-After": str(error.retry_after)},
    )


def network_of(host: str) -> str:
    """One home usually gets a whole IPv6 /64, so its addresses must share one bucket."""
    try:
        address = ip_address(host)
    except ValueError:
        return "unknown"
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return address.exploded[:19]  # the first four of eight groups
    return str(address)


async def take_or_refuse(buckets: Buckets, take: Take) -> None:
    try:
        await buckets.take([take])
    except RateLimitedError as error:
        raise too_many_requests(error) from None
    except LimitsUnavailableError:
        # Without this, a broken Redis would lock everybody out.
        logger.exception("Rate limits are not available, so a request went on without one")


async def limit_caller(request: Request, redis: RedisDep, settings: SettingsDep) -> None:
    """For routes before login. Passwords are guessed here, and hashing them keeps us busy.

    All of them share one bucket, or a caller could use each route in turn. The address is the one
    of the connection. Uvicorn replaces it with X-Forwarded-For only for proxies that we trust.
    """
    host = request.client.host if request.client else ""
    key = f"limit:caller:{network_of(host)}"
    await take_or_refuse(Buckets(redis), Take(key, settings.public_requests_per_minute))


async def limit_uploads(auth: AuthDep, redis: RedisDep, settings: SettingsDep) -> None:
    key = f"limit:uploads:{auth.org_id}:{auth.user_id}"
    await take_or_refuse(Buckets(redis), Take(key, settings.uploads_per_minute))


LimitCaller = Depends(limit_caller)
LimitUploads = Depends(limit_uploads)
