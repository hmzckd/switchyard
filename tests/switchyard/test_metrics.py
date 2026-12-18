import uuid
from datetime import UTC, datetime
from typing import Any

from httpx2 import AsyncClient

from switchyard.keys.secrets import hash_key
from switchyard.usage.entries import UsageEntry
from switchyard.usage.metrics import Metrics
from tests.support.keys import TEST_KEY, StaticKeys
from tests.support.metrics import present, scrape, value
from tests.support.polling import eventually
from tests.support.sse import DONE, parse_events
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "is the train late?"}],
}
TARGET = {"alias": "cloud-sim", "provider": "fake", "model": "sim-large"}


def entry(**fields: Any) -> UsageEntry:
    defaults: dict[str, Any] = {
        "request_id": "r1",
        "key_id": uuid.uuid7(),
        "alias": "cloud-sim",
        "provider": "fake",
        "model": "sim-large",
        "prompt_tokens": 10,
        "completion_tokens": 30,
        "tokens_estimated": False,
        "cost_micro_usd": 160,
        "reference_cost_micro_usd": 160,
        "ttft_ms": None,
        "duration_ms": 1200,
        "status": "ok",
        "fallback_used": False,
        "cache": "bypass",
        "saved_micro_usd": 0,
        "created_at": datetime.now(UTC),
    }
    return UsageEntry(**{**defaults, **fields})


def sample(metrics: Metrics, name: str, **labels: str) -> float | None:
    return metrics.registry.get_sample_value(name, labels)


async def recorded(usage: MemorySink, count: int) -> None:
    async def enough() -> bool:
        return len(usage.entries) == count

    await eventually(enough)


async def test_metrics_are_open_to_scrape_without_a_key(client: AsyncClient) -> None:
    response = await client.get("/metrics", headers={"authorization": ""})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain; version=")
    assert "# TYPE switchyard_requests_total counter" in response.text
    assert "# TYPE switchyard_ttft_seconds histogram" in response.text


async def test_a_chat_request_is_counted_with_the_target_that_answered(
    client: AsyncClient, usage: MemorySink
) -> None:
    await client.post("/v1/chat/completions", json=CHAT)
    await recorded(usage, 1)
    [answered] = usage.entries

    text = await scrape(client)

    assert value(text, "switchyard_requests_total", **TARGET, status="ok") == 1
    assert value(text, "switchyard_tokens_total", **TARGET, direction="prompt") == (
        answered.prompt_tokens
    )
    assert value(text, "switchyard_tokens_total", **TARGET, direction="completion") == (
        answered.completion_tokens
    )
    assert value(text, "switchyard_request_duration_seconds_count", **TARGET, status="ok") == 1
    assert value(text, "switchyard_cache_total", alias="cloud-sim", result="bypass") == 1
    assert value(text, "switchyard_ttft_seconds_count") == 0


async def test_a_streamed_answer_records_its_time_to_first_token(
    client: AsyncClient, usage: MemorySink
) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})
    await recorded(usage, 1)
    [streamed] = usage.entries

    text = await scrape(client)

    assert parse_events(response.text)[-1] == DONE
    assert streamed.ttft_ms is not None
    assert value(text, "switchyard_ttft_seconds_count", **TARGET) == 1
    assert value(text, "switchyard_ttft_seconds_sum", **TARGET) == streamed.ttft_ms / 1000
    assert value(text, "switchyard_open_streams", alias="cloud-sim") == 0


async def test_cache_results_are_counted_per_alias(client: AsyncClient, usage: MemorySink) -> None:
    for _ in range(3):
        await client.post("/v1/chat/completions", json={**CHAT, "temperature": 0})
    await recorded(usage, 3)

    text = await scrape(client)

    assert value(text, "switchyard_cache_total", alias="cloud-sim", result="miss") == 1
    assert value(text, "switchyard_cache_total", alias="cloud-sim", result="hit") == 2
    assert value(text, "switchyard_requests_total", **TARGET, status="ok") == 3
    assert value(text, "switchyard_tokens_total", **TARGET, direction="completion") == (
        usage.entries[0].completion_tokens
    )


async def test_an_embedding_request_is_counted(client: AsyncClient, usage: MemorySink) -> None:
    await client.post("/v1/embeddings", json={"model": "embed", "input": "platform 3"})
    await recorded(usage, 1)

    text = await scrape(client)

    embedding = {"alias": "embed", "provider": "fake", "model": "sim-embed"}
    assert value(text, "switchyard_requests_total", **embedding, status="ok") == 1
    assert value(text, "switchyard_tokens_total", **embedding, direction="prompt") > 0
    assert value(text, "switchyard_tokens_total", **embedding, direction="completion") == 0


async def test_no_api_key_ends_up_in_a_label(
    client: AsyncClient, usage: MemorySink, keys: StaticKeys
) -> None:
    await client.post("/v1/chat/completions", json={**CHAT, "temperature": 0})
    await client.post("/v1/chat/completions", json={**CHAT, "stream": True})
    await recorded(usage, 2)
    caller = keys.records[hash_key(TEST_KEY)]

    text = await scrape(client)

    assert str(caller.id) not in text
    assert caller.name not in text
    assert TEST_KEY[:10] not in text
    assert "key" not in {
        name for line in text.splitlines() if not line.startswith("#") for name in label_names(line)
    }


async def test_every_series_the_catalog_allows_is_there_before_the_first_request(
    client: AsyncClient,
) -> None:
    text = await scrape(client)

    backup = {"alias": "chat-smart", "provider": "fake", "model": "sim-large"}
    first = {"alias": "chat-smart", "provider": "fake", "model": "sim-small"}
    embed = {"alias": "embed", "provider": "fake", "model": "sim-embed"}
    assert present(text, "switchyard_requests_total", **backup, status="ok") == [0.0]
    assert present(text, "switchyard_requests_total", **embed, status="limited") == [0.0]
    assert present(text, "switchyard_request_duration_seconds_count", **first, status="error") == [
        0.0
    ]
    assert present(text, "switchyard_ttft_seconds_count", **backup) == [0.0]
    assert present(text, "switchyard_tokens_total", **backup, direction="completion") == [0.0]
    assert present(text, "switchyard_fallback_total", **backup) == [0.0]
    assert present(text, "switchyard_cache_total", alias="faq", result="semantic-hit") == [0.0]
    assert present(text, "switchyard_cache_total", alias="embed", result="bypass") == [0.0]
    assert present(text, "switchyard_open_streams", alias="chat-smart") == [0.0]
    assert present(text, "switchyard_semantic_distance_count", alias="faq") == [0.0]


async def test_series_that_can_never_happen_are_not_made_up(client: AsyncClient) -> None:
    text = await scrape(client)

    first = {"alias": "chat-smart", "provider": "fake", "model": "sim-small"}
    embed = {"alias": "embed", "provider": "fake", "model": "sim-embed"}
    assert present(text, "switchyard_fallback_total", **first) == []
    assert present(text, "switchyard_ttft_seconds_count", **embed) == []
    assert present(text, "switchyard_tokens_total", **embed, direction="completion") == []
    assert present(text, "switchyard_cache_total", alias="embed", result="miss") == []
    assert present(text, "switchyard_cache_total", alias="cloud-sim", result="semantic-hit") == []
    assert present(text, "switchyard_open_streams", alias="embed") == []
    assert present(text, "switchyard_semantic_distance_count", alias="cloud-sim") == []


def label_names(line: str) -> list[str]:
    if "{" not in line:
        return []
    inside = line[line.index("{") + 1 : line.index("}")]
    return [pair.split("=", 1)[0] for pair in inside.split(",") if "=" in pair]


def test_a_time_to_first_token_lands_in_every_bucket_at_or_above_it() -> None:
    metrics = Metrics()

    metrics.observe(entry(ttft_ms=300))

    bucket = "switchyard_ttft_seconds_bucket"
    assert sample(metrics, bucket, **TARGET, le="0.25") == 0
    assert sample(metrics, bucket, **TARGET, le="0.5") == 1
    assert sample(metrics, bucket, **TARGET, le="120.0") == 1
    assert sample(metrics, bucket, **TARGET, le="+Inf") == 1
    assert sample(metrics, "switchyard_ttft_seconds_sum", **TARGET) == 0.3


def test_a_refused_request_is_counted_without_tokens() -> None:
    metrics = Metrics()

    metrics.observe(entry(status="limited", prompt_tokens=0, completion_tokens=0, duration_ms=2))

    assert sample(metrics, "switchyard_requests_total", **TARGET, status="limited") == 1
    assert sample(metrics, "switchyard_tokens_total", **TARGET, direction="prompt") is None
    assert (
        sample(
            metrics,
            "switchyard_request_duration_seconds_bucket",
            **TARGET,
            status="limited",
            le="0.01",
        )
        == 1
    )


def test_an_answer_from_a_backup_target_counts_as_a_fallback() -> None:
    metrics = Metrics()
    backup = {"alias": "cloud-sim", "provider": "ollama", "model": "gemma3:4b"}

    metrics.observe(entry(provider="ollama", model="gemma3:4b", fallback_used=True))
    metrics.observe(entry())

    assert sample(metrics, "switchyard_fallback_total", **backup) == 1
    assert sample(metrics, "switchyard_fallback_total", **TARGET) is None


def test_skipped_limit_checks_and_semantic_distances_are_counted() -> None:
    metrics = Metrics()

    metrics.redis_failed()
    metrics.redis_failed()
    metrics.nearest_distance("faq", 0.05)
    metrics.nearest_distance("faq", 0.30)

    assert sample(metrics, "switchyard_limiter_fail_open_total") == 2
    distance = "switchyard_semantic_distance_bucket"
    assert sample(metrics, distance, alias="faq", le="0.06") == 1
    assert sample(metrics, distance, alias="faq", le="0.3") == 2
