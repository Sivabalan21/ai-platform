"""The token bucket against a real Redis (needs `make up`)."""

import asyncio
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from app.limits.buckets import (
    Buckets,
    LimitsUnavailableError,
    RateLimitedError,
    Take,
    TooLargeForLimitError,
)


@pytest.fixture
def key() -> str:
    return f"limit:test:{uuid4()}"


async def rewind(redis: Redis, key: str, seconds: int) -> None:
    """Make the bucket look as if it was last used this long ago."""
    await redis.hincrby(key, "at", -seconds * 1000)


async def left(redis: Redis, key: str) -> float:
    return float(await redis.hget(key, "left") or "nan")


async def try_take(buckets: Buckets, *takes: Take) -> bool:
    try:
        await buckets.take(takes)
    except RateLimitedError:
        return False
    return True


async def test_parallel_requests_never_get_more_than_the_limit(redis: Redis, key: str) -> None:
    buckets = Buckets(redis)
    # Far more than there are connections to Redis. They must wait, not fail.
    results = await asyncio.gather(*[try_take(buckets, Take(key, 20)) for _ in range(300)])
    # One token takes 3 s to come back, so a slow machine may let one more through.
    assert 20 <= sum(results) <= 21


async def test_retry_after_is_the_time_until_enough_is_back(redis: Redis, key: str) -> None:
    buckets = Buckets(redis)
    await buckets.take([Take(key, 60, 60)])
    with pytest.raises(RateLimitedError) as error:
        await buckets.take([Take(key, 60, 10)])
    assert error.value.retry_after in (9, 10)


async def test_it_refills_with_time_but_never_above_the_limit(redis: Redis, key: str) -> None:
    buckets = Buckets(redis)
    await buckets.take([Take(key, 60, 60)])
    await rewind(redis, key, 30)
    assert await try_take(buckets, Take(key, 60, 29))
    assert not await try_take(buckets, Take(key, 60, 10))

    await rewind(redis, key, 3_600)
    assert await try_take(buckets, Take(key, 60, 60))
    assert not await try_take(buckets, Take(key, 60, 5))


async def test_all_buckets_or_none(redis: Redis, key: str) -> None:
    """A request that is refused for its tokens must not use up a request."""
    buckets = Buckets(redis)
    requests, tokens = f"{key}:requests", f"{key}:tokens"
    await buckets.take([Take(requests, 10), Take(tokens, 100, 90)])
    assert not await try_take(buckets, Take(requests, 10), Take(tokens, 100, 90))
    assert await left(redis, requests) == 9


async def test_settling_gives_back_or_takes_more(redis: Redis, key: str) -> None:
    buckets = Buckets(redis)
    await buckets.take([Take(key, 100, 80)])
    await buckets.settle([Take(key, 100, -70)])
    assert await left(redis, key) == pytest.approx(90, abs=2)

    await buckets.settle([Take(key, 100, 150)])  # an answer longer than we reserved
    assert await left(redis, key) < 0
    assert not await try_take(buckets, Take(key, 100))

    await buckets.settle([Take(key, 100, -1_000)])
    assert await left(redis, key) == 100


async def test_more_than_a_full_bucket_is_refused_at_once(redis: Redis, key: str) -> None:
    with pytest.raises(TooLargeForLimitError):
        await Buckets(redis).take([Take(key, 10, 11)])


async def test_redis_forgets_a_bucket_once_it_is_full(redis: Redis, key: str) -> None:
    await Buckets(redis).take([Take(key, 60, 30)])
    assert 29_000 < await redis.pttl(key) <= 31_000


async def test_a_redis_that_is_down() -> None:
    async with Redis.from_url("redis://localhost:1") as redis:
        with pytest.raises(LimitsUnavailableError):
            await Buckets(redis).take([Take("x", 1)])
