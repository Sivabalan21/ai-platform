"""Limits how many emails we send, because anybody can sign up and then invite people.

Without this, strangers could fill somebody's mailbox through us, and Amazon could block us.
"""

import asyncio
import hashlib
from uuid import UUID

from fastapi import HTTPException, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.limits.buckets import REDIS_LIMIT

HOUR = 3600  # seconds


async def count_email(redis: Redis, key: str) -> tuple[int, int]:
    """Count one more, and return the count and the seconds until it starts again at zero."""
    async with asyncio.timeout(REDIS_LIMIT), redis.pipeline(transaction=True) as commands:
        commands.set(key, 0, ex=HOUR, nx=True)  # the first email starts the hour
        commands.incr(key)
        commands.ttl(key)
        _, count, seconds = await commands.execute()
    return int(count), int(seconds)


async def limit_emails(
    redis: Redis, settings: Settings, to: str, *, org_id: UUID | None = None
) -> None:
    """Answer 429 when this address, or this organization, had enough emails in the last hour.

    Unlike other limits, this one refuses when Redis does not answer. A missing email can be sent
    later, but one that was sent cannot be taken back.
    """
    # A hash, so that Redis holds no addresses.
    address = hashlib.sha256(to.encode()).hexdigest()
    limits = {f"limit:emails:to:{address}": settings.emails_per_address_per_hour}
    if org_id is not None:
        limits[f"limit:emails:org:{org_id}"] = settings.emails_per_organization_per_hour
    for key, limit in limits.items():
        try:
            count, seconds = await count_email(redis, key)
        except (RedisError, OSError, TimeoutError):
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "Emails cannot be sent now. Try again later"
            ) from None
        if count > limit:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Too many emails. Try again in {seconds // 60 + 1} minutes",
                headers={"Retry-After": str(max(seconds, 1))},
            )
