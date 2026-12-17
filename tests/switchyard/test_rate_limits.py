from typing import Any

import openai
import pytest
from httpx2 import AsyncClient

from switchyard.keys.secrets import hash_key
from tests.support.keys import TEST_KEY, StaticKeys, key_record
from tests.support.limits import MemoryLimiter
from tests.support.metrics import scrape, value
from tests.support.polling import eventually
from tests.support.recording import RecordingTransport
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "is the train late?"}],
}
STREAM: dict[str, Any] = {**CHAT, "stream": True}
EMBEDDING: dict[str, Any] = {"model": "embed", "input": "platform 3"}


def limit_caller(keys: StaticKeys, **limits: int) -> None:
    keys.records[hash_key(TEST_KEY)] = key_record(**limits)


async def test_every_answer_says_how_many_requests_are_left_this_minute(
    client: AsyncClient,
) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert response.headers["x-ratelimit-limit-requests"] == "60"
    assert response.headers["x-ratelimit-remaining-requests"] == "59"
    assert response.headers["x-ratelimit-reset-requests"] == "30s"


async def test_the_request_over_the_minute_limit_gets_a_429_and_never_reaches_the_provider(
    client: AsyncClient, keys: StaticKeys, upstream: RecordingTransport
) -> None:
    limit_caller(keys, rpm_limit=2)

    responses = [await client.post("/v1/chat/completions", json=CHAT) for _ in range(3)]

    assert [r.status_code for r in responses] == [200, 200, 429]
    refused = responses[2]
    assert refused.json()["error"] == {
        "message": "Rate limit reached: this API key may send 2 requests per minute.",
        "type": "requests",
        "param": None,
        "code": "requests_per_minute",
    }
    assert refused.headers["retry-after"] == "30"
    assert refused.headers["x-ratelimit-remaining-requests"] == "0"
    assert len(upstream.requests) == 2


async def test_embeddings_count_against_the_same_minute(
    client: AsyncClient, keys: StaticKeys
) -> None:
    limit_caller(keys, rpm_limit=1)

    first = await client.post("/v1/embeddings", json=EMBEDDING)
    second = await client.post("/v1/chat/completions", json=CHAT)

    assert first.status_code == 200
    assert first.headers["x-ratelimit-remaining-requests"] == "0"
    assert second.status_code == 429


async def test_a_refused_request_is_recorded_as_limited_and_costs_nothing(
    client: AsyncClient, keys: StaticKeys, usage: MemorySink
) -> None:
    limit_caller(keys, rpm_limit=1)
    await client.post("/v1/chat/completions", json=CHAT)

    refused = await client.post("/v1/chat/completions", json=CHAT)

    async def both_recorded() -> bool:
        return len(usage.entries) == 2

    await eventually(both_recorded)
    entry = next(e for e in usage.entries if e.request_id == refused.headers["x-request-id"])
    assert entry.status == "limited"
    assert (entry.prompt_tokens, entry.completion_tokens, entry.cost_micro_usd) == (0, 0, 0)


async def test_a_stream_over_the_stream_limit_gets_a_429(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter, upstream: RecordingTransport
) -> None:
    limit_caller(keys, max_concurrent_streams=1)
    caller = keys.records[hash_key(TEST_KEY)]
    limits.streams[caller.id].add("a-stream-still-running")

    response = await client.post("/v1/chat/completions", json=STREAM)

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "concurrent_streams"
    assert response.headers["x-ratelimit-limit-streams"] == "1"
    assert response.headers["x-ratelimit-remaining-streams"] == "0"
    assert response.headers["retry-after"] == "1"
    assert response.headers["x-ratelimit-remaining-requests"] == "59"
    assert upstream.requests == []


async def test_a_finished_stream_gives_its_slot_back(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    response = await client.post("/v1/chat/completions", json=STREAM)

    assert response.status_code == 200
    request_id = response.headers["x-request-id"]
    assert limits.opened == [request_id]
    assert limits.closed == [request_id]


async def test_a_stream_that_fails_before_its_first_token_gives_its_slot_back(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    response = await client.post("/v1/chat/completions", json={**STREAM, "model": "broken"})

    assert response.status_code == 502
    assert limits.closed == limits.opened != []


async def test_a_request_without_streaming_takes_no_stream_slot(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    await client.post("/v1/chat/completions", json=CHAT)

    assert limits.opened == []


async def test_requests_pass_without_limit_headers_when_the_limiter_cannot_answer(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    limits.down = True

    response = await client.post("/v1/chat/completions", json=STREAM)

    assert response.status_code == 200
    assert not any(name.startswith("x-ratelimit") for name in response.headers)


async def test_the_openai_library_sees_a_rate_limit_error(
    sdk: openai.AsyncOpenAI, keys: StaticKeys
) -> None:
    limit_caller(keys, rpm_limit=1)
    await sdk.chat.completions.create(**CHAT)

    with pytest.raises(openai.RateLimitError) as refused:
        await sdk.chat.completions.create(**CHAT)

    assert refused.value.code == "requests_per_minute"
    assert refused.value.response.headers["retry-after"] == "30"


async def test_a_refused_request_is_counted_as_limited_in_the_metrics(
    client: AsyncClient, keys: StaticKeys, usage: MemorySink
) -> None:
    limit_caller(keys, rpm_limit=1)
    await client.post("/v1/chat/completions", json=CHAT)
    await client.post("/v1/chat/completions", json=CHAT)

    async def both_recorded() -> bool:
        return len(usage.entries) == 2

    await eventually(both_recorded)
    text = await scrape(client)
    target = {"alias": "cloud-sim", "provider": "fake", "model": "sim-large"}
    assert value(text, "switchyard_requests_total", **target, status="ok") == 1
    assert value(text, "switchyard_requests_total", **target, status="limited") == 1
