import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

import httpx2
import openai
import pytest

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from switchyard.app import create_app
from tests.support.cache import MemoryCache
from tests.support.catalog import catalog_with_backup, fake_catalog
from tests.support.keys import TEST_KEY, StaticKeys, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.metrics import scrape, value
from tests.support.polling import eventually
from tests.support.servers import running_server
from tests.support.sse import DONE, json_events, parse_events, streamed_text
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "hello"}],
    "stream": True,
}
DETERMINISTIC = {**CHAT, "temperature": 0}


@asynccontextmanager
async def fake_and_gateway(
    first_token_delay_ms: float = 0,
    fake_provider: dict[str, Any] | None = None,
    usage: MemorySink | None = None,
    limits: MemoryLimiter | None = None,
    cache: MemoryCache | None = None,
    **gateway_settings: Any,
) -> AsyncIterator[tuple[httpx2.AsyncClient, httpx2.AsyncClient]]:
    fake_settings = FakeSettings(
        _env_file=None,
        first_token_delay_ms=first_token_delay_ms,
        tokens_per_second=100,
        completion_tokens=200,
    )
    async with running_server(create_fake_app(fake_settings)) as fake_url:
        settings = make_settings(**gateway_settings)
        catalog = fake_catalog(f"{fake_url}/v1", **(fake_provider or {}))
        gateway_app = create_app(
            settings,
            catalog=catalog,
            keys=StaticKeys(),
            usage_sink=usage or MemorySink(),
            limiter=limits or MemoryLimiter(),
            cache=cache or MemoryCache(),
        )
        async with (
            running_server(gateway_app) as gateway_url,
            httpx2.AsyncClient(base_url=fake_url) as fake,
            httpx2.AsyncClient(base_url=gateway_url, headers=auth()) as gateway,
        ):
            yield fake, gateway


@asynccontextmanager
async def fake_backup_and_gateway(
    usage: MemorySink, **gateway_settings: Any
) -> AsyncIterator[tuple[httpx2.AsyncClient, httpx2.AsyncClient, httpx2.AsyncClient]]:
    fake_settings = FakeSettings(
        _env_file=None, first_token_delay_ms=0, tokens_per_second=100, completion_tokens=20
    )
    async with (
        running_server(create_fake_app(fake_settings)) as fake_url,
        running_server(create_fake_app(fake_settings)) as backup_url,
    ):
        gateway_app = create_app(
            make_settings(**gateway_settings),
            catalog=catalog_with_backup(f"{fake_url}/v1", f"{backup_url}/v1"),
            keys=StaticKeys(),
            usage_sink=usage,
            limiter=MemoryLimiter(),
            cache=MemoryCache(),
        )
        async with (
            running_server(gateway_app) as gateway_url,
            httpx2.AsyncClient(base_url=fake_url) as fake,
            httpx2.AsyncClient(base_url=backup_url) as backup,
            httpx2.AsyncClient(base_url=gateway_url, headers=auth()) as gateway,
        ):
            yield fake, backup, gateway


async def fake_stats(fake: httpx2.AsyncClient) -> dict[str, int]:
    response = await fake.get("/_stats")
    stats: dict[str, int] = response.json()
    return stats


async def test_disconnecting_from_the_gateway_stops_the_provider() -> None:
    usage = MemorySink()
    limits = MemoryLimiter()
    async with fake_and_gateway(usage=usage, limits=limits) as (fake, gateway):
        async with gateway.stream("POST", "/v1/chat/completions", json=CHAT) as response:
            lines = response.aiter_lines()
            for _ in range(10):
                await anext(lines)

        async def provider_stream_cancelled() -> bool:
            return (await fake_stats(fake))["streams_cancelled"] == 1

        await eventually(provider_stream_cancelled, within_seconds=1)
        generated = (await fake_stats(fake))["tokens_generated"]
        await asyncio.sleep(0.2)
        after = await fake_stats(fake)

    assert after["tokens_generated"] == generated
    assert generated < 200
    [entry] = usage.entries
    assert entry.status == "cancelled"
    assert limits.closed == [entry.request_id]
    assert not any(limits.streams.values())
    [(_, settled)] = limits.settled
    assert entry.tokens_estimated
    assert settled == entry.tokens
    assert entry.tokens_estimated
    assert 0 < entry.completion_tokens < 200


async def test_a_provider_that_goes_silent_ends_with_a_timeout_event() -> None:
    async with fake_and_gateway(upstream_idle_timeout_seconds=0.3) as (fake, gateway):
        await fake.put("/_behavior", json={"fail": "stall", "fail_after_tokens": 5})
        response = await gateway.post("/v1/chat/completions", json=CHAT)
        stats = await fake_stats(fake)

    events = json_events(response.text)
    assert response.status_code == 200
    assert events[-1]["error"]["code"] == "upstream_timeout"
    assert parse_events(response.text)[-1] == DONE
    assert stats["streams_cancelled"] == 1


async def test_a_provider_that_breaks_the_connection_ends_with_an_error_event() -> None:
    usage = MemorySink()
    async with fake_and_gateway(usage=usage) as (fake, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 5})
        response = await gateway.post("/v1/chat/completions", json=CHAT)

    events = json_events(response.text)
    assert events[-1]["error"]["code"] == "upstream_error"
    assert "connection broke" in events[-1]["error"]["message"]
    [entry] = usage.entries
    assert entry.status == "error"
    assert entry.tokens_estimated
    assert entry.prompt_tokens == 2
    assert entry.completion_tokens > 0


async def test_the_official_client_raises_on_a_mid_stream_error() -> None:
    async with fake_and_gateway() as (fake, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 5})
        async with openai.AsyncOpenAI(
            base_url=str(gateway.base_url.join("/v1")), api_key=TEST_KEY, max_retries=0
        ) as sdk:
            stream = await sdk.chat.completions.create(
                model="cloud-sim", messages=[{"role": "user", "content": "hi"}], stream=True
            )
            with pytest.raises(openai.APIError) as caught:
                async for _ in stream:
                    pass

    assert "connection broke" in caught.value.message


async def test_no_first_token_in_time_is_a_504_not_a_stream() -> None:
    async with fake_and_gateway(
        first_token_delay_ms=1000, fake_provider={"first_token_timeout_seconds": 0.2}
    ) as (fake, gateway):
        response = await gateway.post("/v1/chat/completions", json=CHAT)
        stats = await fake_stats(fake)

    assert response.status_code == 504
    assert response.headers["content-type"] == "application/json"
    assert stats["streams_cancelled"] == 1


async def test_logs_the_time_to_first_token(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="switchyard.stream")
    async with fake_and_gateway(first_token_delay_ms=200) as (_, gateway):
        await gateway.post(
            "/v1/chat/completions", json={**CHAT, "stream_options": {"include_usage": True}}
        )

    record = next(r for r in caplog.records if r.name == "switchyard.stream")
    args = cast(tuple[Any, ...], record.args)
    status, ttft_ms, prompt_tokens, completion_tokens = args[:4]
    assert status == "completed"
    assert isinstance(ttft_ms, int) and ttft_ms >= 200
    assert (prompt_tokens, completion_tokens) == (1, 200)
    assert args[5:7] == ("cloud-sim", "fake/sim-large")


async def test_a_stream_that_breaks_after_the_first_token_does_not_switch_to_the_backup() -> None:
    usage = MemorySink()
    async with fake_backup_and_gateway(usage) as (fake, backup, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 3})
        response = await gateway.post("/v1/chat/completions", json={**CHAT, "model": "with-backup"})
        backup_stats = await fake_stats(backup)

    events = json_events(response.text)
    assert len(streamed_text(response.text).split()) == 3
    assert events[-1]["error"]["code"] == "upstream_error"
    assert parse_events(response.text)[-1] == DONE
    assert backup_stats["chat_requests"] == 0
    [entry] = usage.entries
    assert entry.status == "error"
    assert not entry.fallback_used


async def test_a_stream_that_breaks_before_the_first_token_switches_to_the_backup() -> None:
    usage = MemorySink()
    async with fake_backup_and_gateway(usage) as (fake, backup, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 0})
        response = await gateway.post("/v1/chat/completions", json={**CHAT, "model": "with-backup"})
        backup_stats = await fake_stats(backup)

    assert response.headers["x-switchyard-provider"] == "backup"
    assert backup_stats["streams_completed"] == 1
    assert len(streamed_text(response.text).split()) == 20
    [entry] = usage.entries
    assert (entry.status, entry.model, entry.fallback_used) == ("ok", "sim-small", True)


async def test_a_target_that_stays_silent_is_left_after_the_first_token_timeout() -> None:
    usage = MemorySink()
    async with fake_backup_and_gateway(usage, upstream_first_token_timeout_seconds=0.3) as (
        fake,
        backup,
        gateway,
    ):
        await fake.put("/_behavior", json={"fail": "hang"})
        response = await gateway.post("/v1/chat/completions", json={**CHAT, "model": "with-backup"})
        fake_after = await fake_stats(fake)
        backup_after = await fake_stats(backup)

    assert response.headers["x-switchyard-provider"] == "backup"
    assert parse_events(response.text)[-1] == DONE
    assert fake_after["streams_cancelled"] == 1
    assert backup_after["streams_completed"] == 1
    [entry] = usage.entries
    assert entry.duration_ms >= 300
    assert entry.ttft_ms is not None and entry.ttft_ms < 300


async def test_streams_that_break_half_way_open_the_breaker_too() -> None:
    usage = MemorySink()
    async with fake_backup_and_gateway(usage) as (fake, backup, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 3})
        for _ in range(5):
            await gateway.post("/v1/chat/completions", json={**CHAT, "model": "with-backup"})
        response = await gateway.post("/v1/chat/completions", json={**CHAT, "model": "with-backup"})
        fake_after = await fake_stats(fake)
        backup_after = await fake_stats(backup)

    assert response.headers["x-switchyard-provider"] == "backup"
    assert fake_after["chat_requests"] == 5
    assert backup_after["chat_requests"] == 1
    assert [entry.status for entry in usage.entries] == ["error"] * 5 + ["ok"]


async def test_a_stream_that_broke_is_not_cached() -> None:
    cache = MemoryCache()
    async with fake_and_gateway(cache=cache) as (fake, gateway):
        await fake.put("/_behavior", json={"fail": "cut", "fail_after_tokens": 3})
        broken = await gateway.post("/v1/chat/completions", json=DETERMINISTIC)
        await fake.put("/_behavior", json={"fail": "none"})
        again = await gateway.post("/v1/chat/completions", json=DETERMINISTIC)

    assert json_events(broken.text)[-1]["error"]["code"] == "upstream_error"
    assert again.headers["x-switchyard-cache"] == "miss"
    assert len(streamed_text(again.text).split()) == 200
    assert parse_events(again.text)[-1] == DONE


async def test_a_stream_the_client_left_is_not_cached() -> None:
    usage = MemorySink()
    cache = MemoryCache()
    async with fake_and_gateway(usage=usage, cache=cache) as (_, gateway):
        async with gateway.stream("POST", "/v1/chat/completions", json=DETERMINISTIC) as response:
            lines = response.aiter_lines()
            for _ in range(10):
                await anext(lines)

        async def recorded() -> bool:
            return len(usage.entries) == 1

        await eventually(recorded, within_seconds=1)

    assert usage.entries[0].status == "cancelled"
    assert usage.entries[0].cache == "miss"
    assert cache.answers == {}


async def test_a_whole_stream_is_cached_and_replayed() -> None:
    cache = MemoryCache()
    async with fake_and_gateway(cache=cache) as (fake, gateway):
        first = await gateway.post("/v1/chat/completions", json=DETERMINISTIC)
        again = await gateway.post("/v1/chat/completions", json=DETERMINISTIC)
        stats = await fake_stats(fake)

    assert (first.headers["x-switchyard-cache"], again.headers["x-switchyard-cache"]) == (
        "miss",
        "hit",
    )
    assert streamed_text(again.text) == streamed_text(first.text)
    assert len(streamed_text(again.text).split()) == 200
    assert parse_events(again.text)[-1] == DONE
    assert stats["chat_requests"] == 1


async def open_streams(gateway: httpx2.AsyncClient) -> float:
    return value(await scrape(gateway), "switchyard_open_streams", alias="cloud-sim")


async def test_a_stream_the_client_left_is_no_longer_counted_as_open() -> None:
    usage = MemorySink()
    async with fake_and_gateway(usage=usage) as (_, gateway):
        async with gateway.stream("POST", "/v1/chat/completions", json=CHAT) as response:
            lines = response.aiter_lines()
            for _ in range(10):
                await anext(lines)
            while_open = await open_streams(gateway)

        async def recorded() -> bool:
            return len(usage.entries) == 1

        await eventually(recorded, within_seconds=1)
        await asyncio.sleep(0.1)
        after = await open_streams(gateway)

    assert usage.entries[0].status == "cancelled"
    assert while_open == 1
    assert after == 0


async def test_a_finished_stream_is_no_longer_counted_as_open() -> None:
    async with fake_and_gateway() as (_, gateway):
        response = await gateway.post("/v1/chat/completions", json=CHAT)
        after = await open_streams(gateway)

    assert parse_events(response.text)[-1] == DONE
    assert after == 0
