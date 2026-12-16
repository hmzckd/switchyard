import asyncio
import logging
import socket
import time
import uuid

import pytest
from redis.asyncio import Redis

from switchyard.limits.redis_limiter import RedisLimiter, connect
from tests.support.clock import Clock

LEASE_SECONDS = 300


def limiter_for(redis: Redis, clock: Clock) -> RedisLimiter:
    return RedisLimiter(redis, lease_seconds=LEASE_SECONDS, clock=clock)


async def test_requests_count_down_within_a_minute_and_the_next_one_is_refused(
    redis: Redis,
) -> None:
    clock = Clock(60 * 30_000_000 + 20)
    limiter = limiter_for(redis, clock)
    key_id = uuid.uuid7()

    decisions = [await limiter.count_request(key_id, limit=3) for _ in range(4)]

    assert [d.allowed for d in decisions if d] == [True, True, True, False]
    assert [d.remaining for d in decisions if d] == [2, 1, 0, 0]
    assert {d.reset_seconds for d in decisions if d} == {40}


async def test_a_new_minute_starts_a_fresh_count(redis: Redis) -> None:
    clock = Clock(60 * 30_000_000 + 59)
    limiter = limiter_for(redis, clock)
    key_id = uuid.uuid7()
    for _ in range(3):
        await limiter.count_request(key_id, limit=2)

    clock.advance(1)
    decision = await limiter.count_request(key_id, limit=2)

    assert decision is not None
    assert decision.allowed
    assert decision.remaining == 1
    assert decision.reset_seconds == 60


async def test_each_key_has_its_own_count(redis: Redis) -> None:
    limiter = limiter_for(redis, Clock())
    busy, quiet = uuid.uuid7(), uuid.uuid7()
    for _ in range(5):
        await limiter.count_request(busy, limit=5)

    decision = await limiter.count_request(quiet, limit=5)

    assert decision is not None
    assert decision.remaining == 4


async def test_minute_counters_clean_themselves_up(redis: Redis) -> None:
    limiter = limiter_for(redis, Clock())
    key_id = uuid.uuid7()

    await limiter.count_request(key_id, limit=5)

    [key] = await redis.keys(f"sy:rpm:{key_id}:*")
    assert 60 < await redis.ttl(key) <= 120


async def test_streams_are_refused_once_the_key_has_its_limit_open(redis: Redis) -> None:
    limiter = limiter_for(redis, Clock())
    key_id = uuid.uuid7()

    first = await limiter.open_stream(key_id, limit=2, request_id="a")
    second = await limiter.open_stream(key_id, limit=2, request_id="b")
    third = await limiter.open_stream(key_id, limit=2, request_id="c")

    assert first is not None and first.allowed and first.remaining == 1
    assert second is not None and second.allowed and second.remaining == 0
    assert third is not None and not third.allowed and third.remaining == 0


async def test_a_closed_stream_frees_its_slot(redis: Redis) -> None:
    limiter = limiter_for(redis, Clock())
    key_id = uuid.uuid7()
    await limiter.open_stream(key_id, limit=1, request_id="a")

    await limiter.close_stream(key_id, "a")
    decision = await limiter.open_stream(key_id, limit=1, request_id="b")

    assert decision is not None
    assert decision.allowed


async def test_a_lease_ends_when_the_longest_possible_stream_would_have_ended(
    redis: Redis,
) -> None:
    clock = Clock()
    limiter = limiter_for(redis, clock)
    key_id = uuid.uuid7()

    await limiter.open_stream(key_id, limit=1, request_id="a")

    key = f"sy:streams:{key_id}"
    assert await redis.zrange(key, 0, -1, withscores=True) == [("a", clock.now + LEASE_SECONDS)]
    assert 0 < await redis.ttl(key) <= LEASE_SECONDS


async def test_streams_of_a_crashed_gateway_free_their_slots_when_the_lease_runs_out(
    redis: Redis,
) -> None:
    clock = Clock()
    crashed = limiter_for(redis, clock)
    key_id = uuid.uuid7()
    await crashed.open_stream(key_id, limit=2, request_id="a")
    await crashed.open_stream(key_id, limit=2, request_id="b")

    restarted = limiter_for(redis, clock)
    refused = await restarted.open_stream(key_id, limit=2, request_id="c")
    clock.advance(LEASE_SECONDS + 1)
    admitted = await restarted.open_stream(key_id, limit=2, request_id="d")

    assert refused is not None and not refused.allowed
    assert admitted is not None and admitted.allowed


async def test_many_streams_opened_at_once_never_exceed_the_limit(redis: Redis) -> None:
    gateways = [limiter_for(connect_like(redis), Clock()) for _ in range(5)]
    key_id = uuid.uuid7()

    decisions = await asyncio.gather(
        *(gateways[n % 5].open_stream(key_id, limit=4, request_id=f"r{n}") for n in range(50))
    )

    assert sum(1 for d in decisions if d and d.allowed) == 4
    for gateway in gateways:
        await gateway.client.aclose()


def connect_like(redis: Redis) -> Redis:
    kwargs = redis.connection_pool.connection_kwargs
    return connect(f"redis://{kwargs['host']}:{kwargs['port']}/0", timeout_seconds=1.0)


def unused_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


async def test_requests_pass_quickly_when_redis_is_unreachable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = connect(f"redis://127.0.0.1:{unused_port()}/0", timeout_seconds=0.5)
    limiter = RedisLimiter(client, lease_seconds=LEASE_SECONDS)
    key_id = uuid.uuid7()
    started = time.perf_counter()

    with caplog.at_level(logging.WARNING, logger="switchyard.limits"):
        counted = await limiter.count_request(key_id, limit=1)
        opened = await limiter.open_stream(key_id, limit=1, request_id="a")
        await limiter.close_stream(key_id, "a")

    assert counted is None
    assert opened is None
    assert time.perf_counter() - started < 1
    assert limiter.fail_open_total == 3
    [warning] = caplog.records
    assert "unreachable" in warning.getMessage()
    await client.aclose()


async def test_the_limiter_says_once_when_redis_is_back(
    redis: Redis, caplog: pytest.LogCaptureFixture
) -> None:
    limiter = limiter_for(redis, Clock())

    async def broken() -> int:
        raise ConnectionError("connection refused")

    async def working() -> int:
        return 1

    with caplog.at_level(logging.WARNING, logger="switchyard.limits"):
        assert await limiter.guarded(broken()) is None
        assert await limiter.guarded(broken()) is None
        assert await limiter.guarded(working()) == 1
        assert await limiter.guarded(working()) == 1

    assert [r.getMessage().split(",")[0] for r in caplog.records] == [
        "Redis is unreachable",
        "Redis is reachable again",
    ]
