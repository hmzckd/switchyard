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
from tests.support.catalog import fake_catalog
from tests.support.keys import TEST_KEY, StaticKeys, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.polling import eventually
from tests.support.servers import running_server
from tests.support.sse import DONE, json_events, parse_events
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "hello"}],
    "stream": True,
}


@asynccontextmanager
async def fake_and_gateway(
    first_token_delay_ms: float = 0,
    fake_provider: dict[str, Any] | None = None,
    usage: MemorySink | None = None,
    limits: MemoryLimiter | None = None,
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
        )
        async with (
            running_server(gateway_app) as gateway_url,
            httpx2.AsyncClient(base_url=fake_url) as fake,
            httpx2.AsyncClient(base_url=gateway_url, headers=auth()) as gateway,
        ):
            yield fake, gateway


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
