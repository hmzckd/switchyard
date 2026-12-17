from typing import Any

import pytest
from httpx2 import AsyncClient

from fakeprovider.config import FakeSettings
from switchyard.config import Settings
from switchyard.keys.secrets import hash_key
from tests.support.cache import MemoryCache, MemorySemanticStore
from tests.support.keys import TEST_KEY, StaticKeys, auth, key_record, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.metrics import scrape, value
from tests.support.polling import eventually
from tests.support.recording import RecordingTransport
from tests.support.sse import DONE, parse_events, streamed_text
from tests.support.usage import MemorySink

QUESTION = "Which platform does the night train leave from?"
REWORDED = "which platform does the NIGHT train leave from"
ONE_WORD_CHANGED = "Which platform does the morning train leave from?"
SECOND_KEY = "sk-sy-second000000000000000000000000000000000"


@pytest.fixture
def fake_settings() -> FakeSettings:
    return FakeSettings(
        _env_file=None,
        first_token_delay_ms=0,
        tokens_per_second=0,
        completion_tokens=5,
        embedding_dimensions=1024,
    )


def asked(content: str, *before: dict[str, str], **fields: Any) -> dict[str, Any]:
    return {
        "model": "faq",
        "temperature": 0,
        "messages": [*before, {"role": "user", "content": content}],
        **fields,
    }


async def ask(client: AsyncClient, body: dict[str, Any]) -> Any:
    return await client.post("/v1/chat/completions", json=body)


def chats(upstream: RecordingTransport) -> int:
    return sum(request.url.path.endswith("/chat/completions") for request in upstream.requests)


def embeddings(upstream: RecordingTransport) -> int:
    return sum(request.url.path.endswith("/embeddings") for request in upstream.requests)


async def test_a_follow_up_in_a_conversation_is_not_answered_from_a_single_question(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    await ask(client, asked("Will it rain tomorrow?"))

    follow_up = await ask(
        client,
        asked(
            "Will it rain tomorrow?",
            {"role": "user", "content": "I am flying to Ankara tonight."},
            {"role": "assistant", "content": "Have a good flight!"},
        ),
    )

    assert follow_up.headers["x-switchyard-cache"] == "miss"
    assert chats(upstream) == 2


async def test_a_different_system_prompt_is_a_different_question(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    await ask(client, asked(QUESTION))

    in_english = await ask(
        client, asked(QUESTION, {"role": "system", "content": "Answer in one word."})
    )

    assert in_english.headers["x-switchyard-cache"] == "miss"
    assert chats(upstream) == 2


async def test_the_same_question_in_other_words_is_answered_from_the_cache(
    client: AsyncClient, upstream: RecordingTransport, similar: MemorySemanticStore
) -> None:
    first = await ask(client, asked(QUESTION))

    reworded = await ask(client, asked(REWORDED))

    assert first.headers["x-switchyard-cache"] == "miss"
    assert reworded.headers["x-switchyard-cache"] == "semantic-hit"
    assert reworded.headers["x-switchyard-cache-distance"] == "0.0000"
    assert reworded.json()["choices"] == first.json()["choices"]
    assert chats(upstream) == 1
    [stored] = similar.questions
    assert stored.question == QUESTION


async def test_a_question_with_one_word_changed_is_a_new_question(
    client: AsyncClient, upstream: RecordingTransport, caplog: pytest.LogCaptureFixture
) -> None:
    await ask(client, asked(QUESTION))

    with caplog.at_level("INFO", logger="switchyard.semantic"):
        other = await ask(client, asked(ONE_WORD_CHANGED))

    assert other.headers["x-switchyard-cache"] == "miss"
    assert chats(upstream) == 2
    [line] = [r.getMessage() for r in caplog.records if "miss" in r.getMessage()]
    assert line.startswith("semantic cache miss nearest=0.1")
    assert "limit=0.0600 alias=faq" in line


@pytest.mark.parametrize("settings", [make_settings(semantic_cache_max_distance=0.2)])
async def test_a_loose_limit_gives_one_question_the_answer_to_another(
    client: AsyncClient, settings: Settings, upstream: RecordingTransport
) -> None:
    night = await ask(client, asked(QUESTION))

    morning = await ask(client, asked(ONE_WORD_CHANGED))

    assert morning.headers["x-switchyard-cache"] == "semantic-hit"
    assert morning.json()["choices"] == night.json()["choices"]
    assert chats(upstream) == 1


async def test_an_alias_without_the_semantic_cache_never_embeds(
    client: AsyncClient, upstream: RecordingTransport, similar: MemorySemanticStore
) -> None:
    for content in (QUESTION, REWORDED):
        response = await ask(client, asked(content, model="cloud-sim"))
        assert response.headers["x-switchyard-cache"] == "miss"

    assert embeddings(upstream) == 0
    assert similar.lookups == 0
    assert similar.questions == []


@pytest.mark.parametrize(
    ("changes", "headers"),
    [
        ({"temperature": 0.7}, {}),
        ({}, {"x-switchyard-cache": "no-store"}),
    ],
    ids=["temperature 0.7", "no-store"],
)
async def test_requests_that_bypass_the_cache_never_embed(
    client: AsyncClient,
    upstream: RecordingTransport,
    changes: dict[str, Any],
    headers: dict[str, str],
) -> None:
    for content in (QUESTION, REWORDED):
        response = await client.post(
            "/v1/chat/completions", json={**asked(content), **changes}, headers=headers
        )
        assert response.headers["x-switchyard-cache"] == "bypass"

    assert embeddings(upstream) == 0


@pytest.mark.parametrize(
    "first",
    [
        asked(QUESTION, max_tokens=20),
        asked(QUESTION, seed=7),
        asked(QUESTION, {"role": "developer", "content": "Be brief."}),
    ],
    ids=["max_tokens", "seed", "developer message"],
)
async def test_the_rest_of_the_request_must_match_exactly(
    client: AsyncClient, upstream: RecordingTransport, first: dict[str, Any]
) -> None:
    await ask(client, first)

    response = await ask(client, asked(REWORDED))

    assert response.headers["x-switchyard-cache"] == "miss"
    assert chats(upstream) == 2


async def test_the_same_system_prompt_still_matches(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    system = {"role": "system", "content": "Answer in one word."}
    await ask(client, asked(QUESTION, system))

    response = await ask(client, asked(REWORDED, system))

    assert response.headers["x-switchyard-cache"] == "semantic-hit"
    assert chats(upstream) == 1


async def test_another_api_key_never_gets_the_first_keys_answer(
    client: AsyncClient, keys: StaticKeys, upstream: RecordingTransport
) -> None:
    keys.records[hash_key(SECOND_KEY)] = key_record(name="second")
    await ask(client, asked(QUESTION))

    other = await client.post(
        "/v1/chat/completions", json=asked(REWORDED), headers=auth(SECOND_KEY)
    )

    assert other.headers["x-switchyard-cache"] == "miss"
    assert chats(upstream) == 2


async def test_a_semantic_hit_is_recorded_with_the_cost_it_saved(
    client: AsyncClient, keys: StaticKeys, usage: MemorySink, limits: MemoryLimiter
) -> None:
    await ask(client, asked(QUESTION))
    spent = sum(limits.tokens.values())

    await ask(client, asked(REWORDED))

    async def both_written() -> bool:
        return len(usage.entries) == 2

    await eventually(both_written)
    miss, hit = usage.entries
    assert (miss.cache, hit.cache) == ("miss", "semantic-hit")
    assert (hit.prompt_tokens, hit.completion_tokens, hit.cost_micro_usd) == (0, 0, 0)
    assert hit.saved_micro_usd == miss.cost_micro_usd > 0
    assert limits.requests[keys.records[hash_key(TEST_KEY)].id] == 2
    assert sum(limits.tokens.values()) == spent


async def test_a_streamed_answer_is_kept_and_replayed_for_a_reworded_stream(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    first = await ask(client, asked(QUESTION, stream=True))

    again = await ask(client, asked(REWORDED, stream=True))

    assert again.headers["x-switchyard-cache"] == "semantic-hit"
    assert streamed_text(again.text) == streamed_text(first.text)
    assert parse_events(again.text)[-1] == DONE
    assert chats(upstream) == 1


async def test_an_exact_hit_is_found_before_any_embedding(
    client: AsyncClient, upstream: RecordingTransport, answers: MemoryCache
) -> None:
    await ask(client, asked(QUESTION))

    again = await ask(client, asked(QUESTION))

    assert again.headers["x-switchyard-cache"] == "hit"
    assert "x-switchyard-cache-distance" not in again.headers
    assert embeddings(upstream) == 1
    assert len(answers.answers) == 1


async def test_a_question_whose_answer_failed_is_not_kept(
    client: AsyncClient,
    fake: AsyncClient,
    upstream: RecordingTransport,
    similar: MemorySemanticStore,
) -> None:
    await fake.put("/_behavior", json={"fail": "500"})

    response = await ask(client, asked(QUESTION))

    assert response.status_code == 502
    assert embeddings(upstream) == 1
    assert similar.questions == []


async def test_the_nearest_distance_of_each_lookup_is_measured(client: AsyncClient) -> None:
    await ask(client, asked(QUESTION))
    await ask(client, asked(REWORDED))
    await ask(client, asked(ONE_WORD_CHANGED))

    text = await scrape(client)

    distance = "switchyard_semantic_distance"
    assert value(text, f"{distance}_count", alias="faq") == 2
    assert value(text, f"{distance}_bucket", alias="faq", le="0.02") == 1
    assert value(text, f"{distance}_bucket", alias="faq", le="0.06") == 1
    assert value(text, f"{distance}_bucket", alias="faq", le="1.0") == 2
