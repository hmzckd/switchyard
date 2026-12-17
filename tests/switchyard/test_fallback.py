from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from switchyard.app import create_app
from switchyard.config import Settings
from tests.support.cache import MemoryCache
from tests.support.catalog import catalog_with_backup
from tests.support.clock import Clock
from tests.support.hosts import Hosts
from tests.support.keys import StaticKeys
from tests.support.limits import MemoryLimiter
from tests.support.metrics import scrape, value
from tests.support.polling import eventually
from tests.support.sse import DONE, parse_events, streamed_text
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "with-backup",
    "messages": [{"role": "user", "content": "is the train late?"}],
}


@pytest.fixture
def backup_app(fake_settings: FakeSettings) -> FastAPI:
    return create_fake_app(fake_settings)


@pytest.fixture
async def backup(backup_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=backup_app)
    async with AsyncClient(transport=transport, base_url="http://backup") as client:
        yield client


@pytest.fixture
def hosts(fake_app: FastAPI, backup_app: FastAPI) -> Hosts:
    return Hosts(fake=fake_app, backup=backup_app)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def gateway_app(
    settings: Settings,
    hosts: Hosts,
    keys: StaticKeys,
    usage: MemorySink,
    limits: MemoryLimiter,
    answers: MemoryCache,
    clock: Clock,
) -> FastAPI:
    return create_app(
        settings,
        catalog=catalog_with_backup(),
        upstream_transport=hosts,
        keys=keys,
        usage_sink=usage,
        limiter=limits,
        cache=answers,
        clock=clock,
    )


async def chat_requests(fake: AsyncClient) -> int:
    count: int = (await fake.get("/_stats")).json()["chat_requests"]
    return count


async def fail(fake: AsyncClient, mode: str = "500") -> None:
    await fake.put("/_behavior", json={"fail": mode})


@pytest.mark.parametrize("mode", ["500", "429"])
async def test_a_failing_target_hands_the_request_to_the_next_one(
    client: AsyncClient, fake: AsyncClient, usage: MemorySink, limits: MemoryLimiter, mode: str
) -> None:
    await fail(fake, mode)

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert response.headers["x-switchyard-provider"] == "backup"
    assert response.headers["x-switchyard-model"] == "sim-small"
    assert response.json()["model"] == "sim-small"
    [entry] = usage.entries
    assert (entry.status, entry.provider, entry.model) == ("ok", "backup", "sim-small")
    assert entry.fallback_used
    [(_, settled)] = limits.settled
    assert settled == entry.tokens


async def test_a_provider_that_is_down_hands_over(
    client: AsyncClient, fake: AsyncClient, backup: AsyncClient
) -> None:
    await fake.post("/_chaos", json={"seconds": 60})

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert await chat_requests(backup) == 1


async def test_a_provider_that_cannot_be_reached_hands_over(
    client: AsyncClient, hosts: Hosts
) -> None:
    hosts.unreachable.add("fake")

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert response.headers["x-switchyard-provider"] == "backup"


async def test_the_first_target_answers_when_it_is_healthy(
    client: AsyncClient, backup: AsyncClient, usage: MemorySink
) -> None:
    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.headers["x-switchyard-provider"] == "fake"
    assert await chat_requests(backup) == 0
    [entry] = usage.entries
    assert not entry.fallback_used


async def test_a_rejected_request_is_not_sent_to_the_backup(
    client: AsyncClient, hosts: Hosts, backup: AsyncClient, fake_settings: FakeSettings
) -> None:
    hosts.serve("fake", create_fake_app(fake_settings.model_copy(update={"api_key": "other"})))

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 502
    assert "Invalid API key" in response.json()["error"]["message"]
    assert await chat_requests(backup) == 0


async def test_when_every_target_fails_the_client_gets_the_last_error(
    client: AsyncClient,
    fake: AsyncClient,
    backup: AsyncClient,
    usage: MemorySink,
    limits: MemoryLimiter,
) -> None:
    await fail(fake)
    await fail(backup, "429")

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 502
    assert "backup" in response.json()["error"]["message"]
    [entry] = usage.entries
    assert (entry.status, entry.provider, entry.tokens) == ("error", "backup", 0)
    assert entry.fallback_used
    [(_, settled)] = limits.settled
    assert settled == 0


async def test_five_failures_in_a_row_open_the_breaker_and_skip_the_target(
    client: AsyncClient, fake: AsyncClient, backup: AsyncClient
) -> None:
    await fail(fake)
    for _ in range(5):
        await client.post("/v1/chat/completions", json=CHAT)

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    assert await chat_requests(fake) == 5
    assert await chat_requests(backup) == 6


async def test_after_30_seconds_one_trial_request_goes_to_the_broken_target(
    client: AsyncClient, fake: AsyncClient, clock: Clock
) -> None:
    await fail(fake)
    for _ in range(5):
        await client.post("/v1/chat/completions", json=CHAT)

    clock.advance(29)
    await client.post("/v1/chat/completions", json=CHAT)
    assert await chat_requests(fake) == 5

    clock.advance(1)
    await client.post("/v1/chat/completions", json=CHAT)
    await client.post("/v1/chat/completions", json=CHAT)
    assert await chat_requests(fake) == 6


async def test_a_successful_trial_brings_the_target_back(
    client: AsyncClient, fake: AsyncClient, clock: Clock
) -> None:
    await fail(fake)
    for _ in range(5):
        await client.post("/v1/chat/completions", json=CHAT)
    await fail(fake, "none")
    clock.advance(30)

    trial = await client.post("/v1/chat/completions", json=CHAT)
    after = await client.post("/v1/chat/completions", json=CHAT)

    assert trial.headers["x-switchyard-provider"] == "fake"
    assert after.headers["x-switchyard-provider"] == "fake"


async def test_when_every_breaker_is_open_the_gateway_answers_503_without_calling_anyone(
    client: AsyncClient,
    fake: AsyncClient,
    backup: AsyncClient,
    clock: Clock,
    usage: MemorySink,
    limits: MemoryLimiter,
) -> None:
    await fail(fake)
    await fail(backup)
    for _ in range(5):
        await client.post("/v1/chat/completions", json=CHAT)
    clock.advance(10)

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "no_available_target"
    assert response.headers["retry-after"] == "20"
    assert await chat_requests(fake) == 5
    assert await chat_requests(backup) == 5
    assert usage.entries[-1].status == "error"
    assert usage.entries[-1].tokens == 0
    assert len(limits.settled) == 6


async def test_a_stream_falls_back_while_nothing_has_been_sent(
    client: AsyncClient, fake: AsyncClient, usage: MemorySink
) -> None:
    await fail(fake)

    response = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    assert response.status_code == 200
    assert response.headers["x-switchyard-provider"] == "backup"
    assert parse_events(response.text)[-1] == DONE
    assert len(streamed_text(response.text).split()) == 5
    [entry] = usage.entries
    assert (entry.status, entry.model) == ("ok", "sim-small")
    assert entry.fallback_used


async def test_embeddings_fall_back_too(
    client: AsyncClient, fake: AsyncClient, usage: MemorySink
) -> None:
    await fake.post("/_chaos", json={"seconds": 60})

    response = await client.post(
        "/v1/embeddings", json={"model": "embed-with-backup", "input": "train"}
    )

    assert response.status_code == 200
    assert response.headers["x-switchyard-provider"] == "backup"
    [entry] = usage.entries
    assert entry.fallback_used


@pytest.mark.parametrize("stream", [False, True])
async def test_an_answer_from_the_backup_is_not_cached(
    client: AsyncClient, fake: AsyncClient, answers: MemoryCache, stream: bool
) -> None:
    deterministic = {**CHAT, "temperature": 0, "stream": stream}
    await fail(fake)
    from_backup = await client.post("/v1/chat/completions", json=deterministic)
    await fail(fake, "none")

    from_primary = await client.post("/v1/chat/completions", json=deterministic)

    assert from_backup.headers["x-switchyard-provider"] == "backup"
    assert from_backup.headers["x-switchyard-cache"] == "miss"
    assert from_primary.headers["x-switchyard-provider"] == "fake"
    assert from_primary.headers["x-switchyard-cache"] == "miss"
    assert len(answers.answers) == 1


async def test_answers_from_the_backup_and_an_open_breaker_show_in_the_metrics(
    client: AsyncClient, fake: AsyncClient, usage: MemorySink
) -> None:
    await fail(fake)
    primary = {"provider": "fake", "model": "sim-large"}
    before = value(await scrape(client), "switchyard_breaker_open", **primary)

    for _ in range(6):
        await client.post("/v1/chat/completions", json=CHAT)

    async def recorded() -> bool:
        return len(usage.entries) == 6

    await eventually(recorded)
    text = await scrape(client)
    backup = {"alias": "with-backup", "provider": "backup", "model": "sim-small"}
    assert value(text, "switchyard_fallback_total", **backup) == 6
    assert value(text, "switchyard_requests_total", **backup, status="ok") == 6
    assert before == 0
    assert value(text, "switchyard_breaker_open", **primary) == 1
    assert value(text, "switchyard_breaker_open", provider="backup", model="sim-small") == 0
