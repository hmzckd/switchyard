import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from httpx2 import ASGITransport, AsyncClient
from redis.asyncio import Redis

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from switchyard.app import create_app
from switchyard.keys.records import KeyRecord
from switchyard.limits.limiter import Limiter
from switchyard.limits.redis_limiter import RedisLimiter
from tests.support.catalog import fake_catalog
from tests.support.clock import Clock
from tests.support.keys import TEST_KEY, StaticKeys, auth, key_record, make_settings
from tests.support.sse import streamed_text
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "which platform?"}],
}
CALLER = key_record(rpm_limit=3, max_concurrent_streams=1)


@asynccontextmanager
async def gateway(
    redis_url: str, limiter: Limiter | None = None, caller: KeyRecord = CALLER
) -> AsyncIterator[AsyncClient]:
    fake = create_fake_app(
        FakeSettings(
            _env_file=None, first_token_delay_ms=100, tokens_per_second=50, completion_tokens=5
        )
    )
    app = create_app(
        make_settings(redis_url=redis_url),
        catalog=fake_catalog(),
        upstream_transport=ASGITransport(app=fake),
        keys=StaticKeys({TEST_KEY: caller}),
        usage_sink=MemorySink(),
        limiter=limiter,
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://gateway", headers=auth()
        ) as client,
    ):
        yield client


async def test_the_minute_limit_is_kept_in_redis(redis_url: str, redis: Redis) -> None:
    limiter = RedisLimiter(redis, lease_seconds=300, clock=Clock())
    async with gateway(redis_url, limiter) as client:
        statuses = [
            (await client.post("/v1/chat/completions", json=CHAT)).status_code for _ in range(4)
        ]

    assert statuses == [200, 200, 200, 429]
    [key] = await redis.keys(f"sy:rpm:{CALLER.id}:*")
    assert await redis.get(key) == "4"


async def test_a_second_stream_at_the_same_time_is_refused_and_the_slot_comes_back(
    redis_url: str, redis: Redis
) -> None:
    stream = {**CHAT, "stream": True}

    async with gateway(redis_url) as client:
        first, second = await asyncio.gather(
            client.post("/v1/chat/completions", json=stream),
            client.post("/v1/chat/completions", json=stream),
        )
        after = await client.post("/v1/chat/completions", json=stream)

    assert sorted([first.status_code, second.status_code]) == [200, 429]
    assert after.status_code == 200
    assert await redis.zcard(f"sy:streams:{CALLER.id}") == 0


async def test_two_answers_at_once_cannot_reserve_more_than_the_daily_budget(
    redis_url: str, redis: Redis
) -> None:
    caller = key_record(daily_token_limit=1500)

    async with gateway(redis_url, caller=caller) as client:
        first, second = await asyncio.gather(
            client.post("/v1/chat/completions", json=CHAT),
            client.post("/v1/chat/completions", json=CHAT),
        )
        after = await client.post("/v1/chat/completions", json=CHAT)

    assert sorted([first.status_code, second.status_code]) == [200, 429]
    assert after.status_code == 200
    answered = [r for r in (first, second, after) if r.status_code == 200]
    [key] = await redis.keys(f"sy:tok:{caller.id}:*")
    assert await redis.get(key) == str(sum(r.json()["usage"]["total_tokens"] for r in answered))


async def test_a_repeated_question_is_answered_from_redis(redis_url: str, redis: Redis) -> None:
    question = {**CHAT, "temperature": 0}

    async with gateway(redis_url) as client:
        miss = await client.post("/v1/chat/completions", json=question)
        hit = await client.post("/v1/chat/completions", json={**question, "stream": True})

    assert miss.headers["x-switchyard-cache"] == "miss"
    assert hit.headers["x-switchyard-cache"] == "hit"
    assert streamed_text(hit.text) == miss.json()["choices"][0]["message"]["content"]
    [key] = await redis.keys(f"sy:cache:{CALLER.id}:*")
    assert 3590 < await redis.ttl(key) <= 3600
