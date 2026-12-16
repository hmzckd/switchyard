import uuid
from collections.abc import Awaitable, Callable

from httpx2 import AsyncClient

from switchyard.keys.secrets import hash_key
from switchyard.usage.entries import UsageEntry
from tests.support.keys import TEST_KEY, StaticKeys
from tests.support.polling import eventually
from tests.support.usage import MemorySink

CHAT = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "how are trains scheduled?"}],
}


def caller_id(keys: StaticKeys) -> uuid.UUID:
    return keys.records[hash_key(TEST_KEY)].id


def recorded(usage: MemorySink, count: int) -> Callable[[], Awaitable[bool]]:
    async def check() -> bool:
        return len(usage.entries) == count

    return check


async def only_entry(usage: MemorySink) -> UsageEntry:
    await eventually(recorded(usage, 1))
    return usage.entries[0]


async def test_a_completion_is_recorded_with_the_providers_token_counts(
    client: AsyncClient, usage: MemorySink, keys: StaticKeys
) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT)

    entry = await only_entry(usage)
    reported = response.json()["usage"]
    assert entry.request_id == response.headers["x-request-id"]
    assert entry.key_id == caller_id(keys)
    assert (entry.alias, entry.provider, entry.model) == ("cloud-sim", "fake", "sim-large")
    assert entry.prompt_tokens == reported["prompt_tokens"]
    assert entry.completion_tokens == reported["completion_tokens"]
    assert not entry.tokens_estimated
    assert entry.cost_micro_usd == entry.prompt_tokens * 1 + entry.completion_tokens * 5
    assert entry.reference_cost_micro_usd == entry.cost_micro_usd
    assert entry.status == "ok"
    assert entry.ttft_ms is None
    assert entry.duration_ms >= 0


async def test_a_free_model_records_what_the_cloud_would_have_charged(
    client: AsyncClient, usage: MemorySink
) -> None:
    await client.post(
        "/v1/chat/completions",
        json={**CHAT, "model": "chat-smart", "messages": [{"role": "user", "content": "x" * 3000}]},
    )

    entry = await only_entry(usage)
    assert entry.model == "sim-small"
    assert entry.cost_micro_usd == 0
    expected = entry.prompt_tokens * 0.05 + entry.completion_tokens * 0.10
    assert entry.reference_cost_micro_usd == round(expected)
    assert entry.reference_cost_micro_usd > 0


async def test_a_stream_is_recorded_with_its_time_to_first_token(
    client: AsyncClient, usage: MemorySink
) -> None:
    async with client.stream("POST", "/v1/chat/completions", json={**CHAT, "stream": True}) as r:
        body = await r.aread()

    entry = await only_entry(usage)
    assert b"[DONE]" in body
    assert b'"usage"' not in body
    assert entry.status == "ok"
    assert entry.completion_tokens == 5
    assert not entry.tokens_estimated
    assert entry.ttft_ms is not None


async def test_a_provider_failure_is_recorded_without_tokens(
    client: AsyncClient, fake: AsyncClient, usage: MemorySink
) -> None:
    await fake.put("/_behavior", json={"fail": "500"})

    response = await client.post("/v1/chat/completions", json=CHAT)

    entry = await only_entry(usage)
    assert response.status_code == 502
    assert entry.status == "error"
    assert (entry.prompt_tokens, entry.completion_tokens, entry.cost_micro_usd) == (0, 0, 0)
    assert not entry.tokens_estimated


async def test_an_embedding_is_recorded_with_input_tokens_only(
    client: AsyncClient, usage: MemorySink
) -> None:
    response = await client.post(
        "/v1/embeddings", json={"model": "embed", "input": ["first text", "second text"]}
    )

    entry = await only_entry(usage)
    assert entry.prompt_tokens == response.json()["usage"]["prompt_tokens"]
    assert entry.completion_tokens == 0
    assert entry.cost_micro_usd == round(entry.prompt_tokens * 0.02)
    assert (entry.alias, entry.model) == ("embed", "sim-embed")


async def test_requests_refused_before_the_provider_are_not_recorded(
    client: AsyncClient, usage: MemorySink
) -> None:
    refused = [
        await client.post("/v1/chat/completions", json={**CHAT, "model": "gpt-9"}),
        await client.post("/v1/chat/completions", json={**CHAT, "max_tokens": 5000}),
        await client.post("/v1/chat/completions", json={**CHAT, "model": "embed"}),
    ]
    accepted = await client.post("/v1/chat/completions", json=CHAT)

    entry = await only_entry(usage)
    assert [response.status_code for response in refused] == [404, 400, 400]
    assert entry.request_id == accepted.headers["x-request-id"]
