import logging
import socket
import time
import uuid

import pytest
from redis.asyncio import Redis

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.redis_cache import RedisCache, cache_key
from switchyard.limits.redis_limiter import connect

ANSWER = CachedAnswer(
    provider="fake",
    model="sim-large",
    completion={
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "model": "sim-large",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "peron dört"}}],
    },
    cost_micro_usd=25,
)
DIGEST = "ab" * 32


def unused_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


async def test_an_answer_is_kept_under_the_key_and_the_fingerprint(redis: Redis) -> None:
    cache = RedisCache(redis, ttl_seconds=3600)
    key_id = uuid.uuid7()

    await cache.put(key_id, DIGEST, ANSWER)

    assert await cache.get(key_id, DIGEST) == ANSWER
    assert await redis.keys("sy:cache:*") == [f"sy:cache:{key_id}:{DIGEST}"]
    assert cache_key(key_id, DIGEST) == f"sy:cache:{key_id}:{DIGEST}"


async def test_an_answer_expires_after_the_ttl(redis: Redis) -> None:
    cache = RedisCache(redis, ttl_seconds=3600)
    key_id = uuid.uuid7()

    await cache.put(key_id, DIGEST, ANSWER)

    assert 3590 < await redis.ttl(cache_key(key_id, DIGEST)) <= 3600


async def test_another_key_or_fingerprint_finds_nothing(redis: Redis) -> None:
    cache = RedisCache(redis, ttl_seconds=3600)
    key_id = uuid.uuid7()
    await cache.put(key_id, DIGEST, ANSWER)

    assert await cache.get(uuid.uuid7(), DIGEST) is None
    assert await cache.get(key_id, "cd" * 32) is None


async def test_without_redis_nothing_is_cached_and_it_is_said_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = connect(f"redis://127.0.0.1:{unused_port()}/0", timeout_seconds=0.5)
    cache = RedisCache(client, ttl_seconds=3600)
    key_id = uuid.uuid7()
    started = time.perf_counter()

    with caplog.at_level(logging.WARNING, logger="switchyard.cache"):
        await cache.put(key_id, DIGEST, ANSWER)
        found = await cache.get(key_id, DIGEST)

    assert found is None
    assert time.perf_counter() - started < 1
    [warning] = caplog.records
    assert warning.getMessage().startswith("Redis is unreachable, answers are not cached")
    await client.aclose()


async def test_the_cache_says_once_when_redis_is_back(
    redis: Redis, caplog: pytest.LogCaptureFixture
) -> None:
    cache = RedisCache(redis, ttl_seconds=3600)

    async def broken() -> int:
        raise ConnectionError("connection refused")

    async def working() -> int:
        return 1

    with caplog.at_level(logging.WARNING, logger="switchyard.cache"):
        assert await cache.guarded(broken()) is None
        assert await cache.guarded(broken()) is None
        assert await cache.guarded(working()) == 1
        assert await cache.guarded(working()) == 1

    assert [r.getMessage().split(",")[0] for r in caplog.records] == [
        "Redis is unreachable",
        "Redis is reachable again",
    ]
