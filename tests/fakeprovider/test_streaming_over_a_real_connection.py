import asyncio
import time
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from fakeprovider.app import create_app
from fakeprovider.config import FakeSettings
from tests.support.polling import eventually
from tests.support.servers import running_server

CHAT: dict[str, Any] = {
    "model": "sim-large",
    "messages": [{"role": "user", "content": "hello"}],
    "stream": True,
}


@pytest.fixture
def slow_app() -> FastAPI:
    settings = FakeSettings(
        _env_file=None, first_token_delay_ms=0, tokens_per_second=100, completion_tokens=200
    )
    return create_app(settings)


async def stats(client: httpx2.AsyncClient) -> dict[str, int]:
    response = await client.get("/_stats")
    result: dict[str, int] = response.json()
    return result


async def test_stops_generating_when_the_client_disconnects(slow_app: FastAPI) -> None:
    async with running_server(slow_app) as url, httpx2.AsyncClient(base_url=url) as client:
        async with client.stream("POST", "/v1/chat/completions", json=CHAT) as response:
            lines = response.aiter_lines()
            for _ in range(10):
                await anext(lines)

        async def cancelled() -> bool:
            return (await stats(client))["streams_cancelled"] == 1

        await eventually(cancelled)
        generated = (await stats(client))["tokens_generated"]
        await asyncio.sleep(0.2)
        after = await stats(client)

    assert after["tokens_generated"] == generated
    assert generated < 200
    assert after["streams_completed"] == 0


async def test_cut_mode_breaks_the_connection_in_the_middle(slow_app: FastAPI) -> None:
    headers = {"x-fake-fail": "cut", "x-fake-fail-after-tokens": "3"}
    received: list[str] = []
    async with running_server(slow_app) as url, httpx2.AsyncClient(base_url=url) as client:
        with pytest.raises(httpx2.RemoteProtocolError):
            async with client.stream(
                "POST", "/v1/chat/completions", json=CHAT, headers=headers
            ) as response:
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        received.append(line)
        after = await stats(client)

    assert len(received) == 4
    assert after["streams_cut"] == 1


async def test_first_token_delay_is_respected(fake_settings: FakeSettings) -> None:
    app = create_app(fake_settings.model_copy(update={"first_token_delay_ms": 300}))
    async with running_server(app) as url, httpx2.AsyncClient(base_url=url) as client:
        started = time.perf_counter()
        async with client.stream("POST", "/v1/chat/completions", json=CHAT) as response:
            await anext(response.aiter_lines())
            waited = time.perf_counter() - started

    assert waited >= 0.3
