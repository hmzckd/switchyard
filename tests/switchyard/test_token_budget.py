from typing import Any

from httpx2 import AsyncClient

from switchyard.keys.secrets import hash_key
from tests.support.keys import TEST_KEY, StaticKeys, key_record
from tests.support.limits import MemoryLimiter
from tests.support.polling import eventually
from tests.support.recording import RecordingTransport
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "is the train late?"}],
}
CHAT_ESTIMATE = 6 + 1024


def budget_caller(keys: StaticKeys, daily_token_limit: int) -> None:
    keys.records[hash_key(TEST_KEY)] = key_record(daily_token_limit=daily_token_limit)


def caller_id(keys: StaticKeys) -> Any:
    return keys.records[hash_key(TEST_KEY)].id


async def test_a_request_reserves_its_prompt_estimate_plus_max_tokens(
    client: AsyncClient,
) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert response.headers["x-ratelimit-limit-tokens"] == "200000"
    assert response.headers["x-ratelimit-remaining-tokens"] == str(200_000 - CHAT_ESTIMATE)
    assert response.headers["x-ratelimit-reset-tokens"] == "1h0m0s"


async def test_after_the_answer_the_budget_holds_the_real_token_count(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter
) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT)

    used = response.json()["usage"]["total_tokens"]
    [(reservation, settled)] = limits.settled
    assert reservation.tokens == CHAT_ESTIMATE
    assert settled == used
    assert limits.tokens[caller_id(keys)] == used


async def test_a_request_that_may_not_fit_today_gets_a_429_and_never_reaches_the_provider(
    client: AsyncClient, keys: StaticKeys, upstream: RecordingTransport, usage: MemorySink
) -> None:
    budget_caller(keys, daily_token_limit=500)

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 429
    error = response.json()["error"]
    assert error["code"] == "tokens_per_day"
    assert "up to 1030 tokens" in error["message"]
    assert "500 of 500 left" in error["message"]
    assert response.headers["retry-after"] == "3600"
    assert response.headers["x-ratelimit-remaining-tokens"] == "500"
    assert upstream.requests == []

    async def recorded() -> bool:
        return len(usage.entries) == 1

    await eventually(recorded)
    assert usage.entries[0].status == "limited"


async def test_a_smaller_max_tokens_fits_where_the_default_does_not(
    client: AsyncClient, keys: StaticKeys
) -> None:
    budget_caller(keys, daily_token_limit=500)

    response = await client.post("/v1/chat/completions", json={**CHAT, "max_tokens": 100})

    assert response.status_code == 200
    assert response.headers["x-ratelimit-remaining-tokens"] == str(500 - 106)


async def test_a_provider_failure_gives_the_whole_reservation_back(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter
) -> None:
    for stream in (False, True):
        response = await client.post(
            "/v1/chat/completions", json={**CHAT, "model": "broken", "stream": stream}
        )
        assert response.status_code == 502

    assert [used for _, used in limits.settled] == [0, 0]
    assert limits.tokens[caller_id(keys)] == 0


async def test_a_stream_refused_for_too_many_open_streams_gives_its_reservation_back(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter
) -> None:
    keys.records[hash_key(TEST_KEY)] = key_record(max_concurrent_streams=1)
    limits.streams[caller_id(keys)].add("a-stream-still-running")

    response = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "concurrent_streams"
    assert limits.tokens[caller_id(keys)] == 0


async def test_a_completed_stream_settles_with_the_providers_count(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter, usage: MemorySink
) -> None:
    await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    async def recorded() -> bool:
        return len(usage.entries) == 1

    await eventually(recorded)
    [(_, settled)] = limits.settled
    assert settled == usage.entries[0].tokens
    assert not usage.entries[0].tokens_estimated


async def test_embeddings_reserve_only_their_input(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    response = await client.post("/v1/embeddings", json={"model": "embed", "input": "platform 3"})

    assert response.headers["x-ratelimit-remaining-tokens"] == str(200_000 - 4)
    [(reservation, settled)] = limits.settled
    assert reservation.tokens == 4
    assert settled == response.json()["usage"]["prompt_tokens"]
