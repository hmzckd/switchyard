from typing import Any

import pytest
from httpx2 import AsyncClient

from switchyard.keys.secrets import hash_key
from tests.support.cache import MemoryCache
from tests.support.keys import TEST_KEY, StaticKeys, auth, key_record
from tests.support.limits import MemoryLimiter
from tests.support.polling import eventually
from tests.support.recording import RecordingTransport
from tests.support.sse import DONE, json_events, parse_events, streamed_text
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "which platform does the night train leave from?"}],
    "temperature": 0,
}
SECOND_KEY = "sk-sy-second000000000000000000000000000000000"


async def ask(client: AsyncClient, **changes: Any) -> Any:
    headers = changes.pop("headers", None)
    body = {name: value for name, value in {**CHAT, **changes}.items() if value is not None}
    return await client.post("/v1/chat/completions", json=body, headers=headers)


async def recorded(usage: MemorySink, count: int) -> None:
    async def written() -> bool:
        return len(usage.entries) == count

    await eventually(written)


def message(response: Any) -> str:
    content: str = response.json()["choices"][0]["message"]["content"]
    return content


async def test_the_same_question_twice_reaches_the_provider_once(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    first = await ask(client)
    second = await ask(client)

    assert first.headers["x-switchyard-cache"] == "miss"
    assert second.headers["x-switchyard-cache"] == "hit"
    assert second.json()["choices"] == first.json()["choices"]
    assert second.json()["usage"] == first.json()["usage"]
    assert second.json()["id"] != first.json()["id"]
    assert second.headers["x-switchyard-provider"] == "fake"
    assert second.headers["x-switchyard-model"] == "sim-large"
    assert len(upstream.requests) == 1


async def test_a_hit_counts_as_a_request_but_reserves_no_tokens(
    client: AsyncClient, keys: StaticKeys, limits: MemoryLimiter
) -> None:
    await ask(client)
    spent = sum(limits.tokens.values())

    hit = await ask(client)

    caller = keys.records[hash_key(TEST_KEY)].id
    assert limits.requests[caller] == 2
    assert sum(limits.tokens.values()) == spent
    assert hit.headers["x-ratelimit-remaining-requests"] == "58"
    assert "x-ratelimit-remaining-tokens" not in hit.headers


async def test_a_streamed_hit_takes_no_stream_slot(
    client: AsyncClient, limits: MemoryLimiter
) -> None:
    await ask(client)

    hit = await ask(client, stream=True)

    assert hit.headers["x-switchyard-cache"] == "hit"
    assert limits.opened == []


async def test_usage_shows_the_miss_and_the_cost_the_hit_saved(
    client: AsyncClient, usage: MemorySink
) -> None:
    await ask(client)
    await ask(client)

    await recorded(usage, 2)
    miss, hit = usage.entries
    assert (miss.cache, hit.cache) == ("miss", "hit")
    assert miss.cost_micro_usd > 0
    assert miss.saved_micro_usd == 0
    assert (hit.prompt_tokens, hit.completion_tokens, hit.cost_micro_usd) == (0, 0, 0)
    assert hit.reference_cost_micro_usd == 0
    assert hit.saved_micro_usd == miss.cost_micro_usd
    assert (hit.provider, hit.model, hit.status) == ("fake", "sim-large", "ok")


@pytest.mark.parametrize(
    "changes",
    [
        {"temperature": None},
        {"temperature": 0.7},
        {"headers": {"x-switchyard-cache": "no-store"}},
        {"headers": {"x-switchyard-cache": "NO-STORE"}},
        {"tools": [{"type": "function", "function": {"name": "timetable"}}]},
    ],
    ids=["no temperature", "temperature 0.7", "no-store", "no-store upper case", "tools"],
)
async def test_requests_that_must_not_be_cached_go_to_the_provider_every_time(
    client: AsyncClient,
    upstream: RecordingTransport,
    usage: MemorySink,
    answers: MemoryCache,
    changes: dict[str, Any],
) -> None:
    responses = [await ask(client, **changes) for _ in range(2)]

    assert [r.headers["x-switchyard-cache"] for r in responses] == ["bypass", "bypass"]
    assert len(upstream.requests) == 2
    assert answers.answers == {}
    assert answers.lookups == 0
    await recorded(usage, 2)
    assert {entry.cache for entry in usage.entries} == {"bypass"}


@pytest.mark.parametrize(
    "changes",
    [
        {"messages": [{"role": "user", "content": "which platform does the day train use?"}]},
        {"max_tokens": 3},
        {"seed": 7},
        {"top_p": 0.5},
        {"response_format": {"type": "json_object"}},
        {"model": "chat-smart"},
    ],
    ids=["message", "max_tokens", "seed", "top_p", "response_format", "alias"],
)
async def test_any_change_that_can_change_the_answer_is_a_new_question(
    client: AsyncClient, upstream: RecordingTransport, changes: dict[str, Any]
) -> None:
    await ask(client)

    response = await ask(client, **changes)

    assert response.headers["x-switchyard-cache"] == "miss"
    assert len(upstream.requests) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"user": "someone-else"},
        {"stream": True},
        {"stream": True, "stream_options": {"include_usage": True}},
        {"max_tokens": 1024},
        {"temperature": 0.0},
    ],
    ids=["user", "stream", "stream with usage", "the alias default spelled out", "0.0"],
)
async def test_changes_that_cannot_change_the_answer_still_hit(
    client: AsyncClient, upstream: RecordingTransport, changes: dict[str, Any]
) -> None:
    await ask(client)

    response = await ask(client, **changes)

    assert response.headers["x-switchyard-cache"] == "hit"
    assert len(upstream.requests) == 1


async def test_a_hit_is_streamed_word_by_word_when_the_client_asks_for_a_stream(
    client: AsyncClient,
) -> None:
    first = await ask(client)

    hit = await ask(client, stream=True)

    assert hit.headers["content-type"].startswith("text/event-stream")
    assert streamed_text(hit.text) == message(first)
    events = json_events(hit.text)
    words = [event for event in events if event["choices"][0]["delta"].get("content")]
    assert len(words) == len(message(first).split())
    assert events[0]["choices"][0]["delta"]["role"] == "assistant"
    assert events[-1]["choices"][0]["finish_reason"] == "stop"
    assert all(event["object"] == "chat.completion.chunk" for event in events)
    assert len({event["id"] for event in events}) == 1
    assert parse_events(hit.text)[-1] == DONE


async def test_a_streamed_hit_ends_with_usage_only_when_the_client_asks(
    client: AsyncClient,
) -> None:
    first = await ask(client)

    without = await ask(client, stream=True)
    with_usage = await ask(client, stream=True, stream_options={"include_usage": True})

    assert all("usage" not in event for event in json_events(without.text))
    last = json_events(with_usage.text)[-1]
    assert last["choices"] == []
    assert last["usage"] == first.json()["usage"]


async def test_a_streamed_answer_is_cached_and_served_to_a_normal_request(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    streamed = await ask(client, stream=True)

    hit = await ask(client)

    assert hit.headers["x-switchyard-cache"] == "hit"
    assert message(hit) == streamed_text(streamed.text)
    assert hit.json()["choices"][0]["finish_reason"] == "stop"
    assert hit.json()["object"] == "chat.completion"
    assert hit.json()["usage"]["completion_tokens"] == 5
    assert len(upstream.requests) == 1


async def test_another_api_key_never_gets_the_first_keys_answer(
    client: AsyncClient, keys: StaticKeys, upstream: RecordingTransport
) -> None:
    keys.records[hash_key(SECOND_KEY)] = key_record(name="second")
    await ask(client)

    other = await ask(client, headers=auth(SECOND_KEY))
    again = await ask(client, headers=auth(SECOND_KEY))

    assert other.headers["x-switchyard-cache"] == "miss"
    assert again.headers["x-switchyard-cache"] == "hit"
    assert message(other) == message(again)
    assert len(upstream.requests) == 2


async def test_a_failed_answer_is_not_cached(
    client: AsyncClient, fake: AsyncClient, answers: MemoryCache
) -> None:
    await fake.put("/_behavior", json={"fail": "500"})

    response = await ask(client)

    assert response.status_code == 502
    assert answers.answers == {}
