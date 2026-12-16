from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from switchyard.app import create_app
from switchyard.openai.schemas import ChatCompletion
from switchyard.routing.router import Router
from switchyard.streaming import StreamTimeouts
from tests.support.catalog import fake_catalog
from tests.support.keys import StaticKeys, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.recording import RecordingTransport
from tests.support.usage import MemorySink

CHAT: dict[str, Any] = {
    "model": "cloud-sim",
    "messages": [{"role": "user", "content": "where is the train"}],
}


async def test_proxies_a_completion_unchanged(client: AsyncClient, fake: AsyncClient) -> None:
    direct = await fake.post("/v1/chat/completions", json={**CHAT, "model": "sim-large"})
    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 200
    body = response.json()
    assert body["choices"] == direct.json()["choices"]
    assert body["usage"] == {"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}
    assert body["model"] == "sim-large"
    assert response.headers["x-switchyard-provider"] == "fake"
    assert response.headers["x-switchyard-model"] == "sim-large"


async def test_sends_the_real_model_and_the_alias_defaults(
    client: AsyncClient, upstream: RecordingTransport
) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, "model": "chat-smart"})

    assert response.status_code == 200
    sent = upstream.last_body()
    assert sent["model"] == "sim-small"
    assert sent["reasoning_effort"] == "none"
    assert sent["max_tokens"] == 64


async def test_an_unknown_alias_is_a_404(client: AsyncClient, fake: AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, "model": "gpt-9"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "model_not_found"
    assert (await fake.get("/_stats")).json()["chat_requests"] == 0


async def test_more_tokens_than_the_alias_allows_is_a_400(
    client: AsyncClient, fake: AsyncClient
) -> None:
    for stream in (False, True):
        response = await client.post(
            "/v1/chat/completions",
            json={**CHAT, "model": "chat-smart", "max_tokens": 65, "stream": stream},
        )

        assert response.status_code == 400
        assert response.json()["error"]["param"] == "max_tokens"
    assert (await fake.get("/_stats")).json()["chat_requests"] == 0


async def test_every_response_gets_its_own_request_id(client: AsyncClient) -> None:
    first = await client.post("/v1/chat/completions", json=CHAT)
    second = await client.get("/health")

    first_id = first.headers["x-request-id"]
    assert len(first_id) == 32
    assert first_id != second.headers["x-request-id"]


@pytest.mark.parametrize(
    ("change", "param"),
    [
        ({"messages": []}, "messages"),
        ({"temperature": 3}, "temperature"),
        ({"max_tokens": 0}, "max_tokens"),
    ],
)
async def test_invalid_requests_are_rejected_before_reaching_the_provider(
    client: AsyncClient, fake: AsyncClient, change: dict[str, Any], param: str
) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, **change})

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["type"] == "invalid_request_error"
    assert error["param"] == param
    assert (await fake.get("/_stats")).json()["chat_requests"] == 0


@pytest.mark.parametrize("failure", ["500", "429"])
async def test_provider_failures_become_a_502(
    client: AsyncClient, fake: AsyncClient, failure: str
) -> None:
    await fake.put("/_behavior", json={"fail": failure})

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"


async def test_an_alias_pointing_at_a_missing_model_is_a_gateway_problem(
    client: AsyncClient,
) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, "model": "broken"})

    assert response.status_code == 502
    assert "does not exist" in response.json()["error"]["message"]


async def test_a_provider_that_is_down_becomes_a_502(
    client: AsyncClient, fake: AsyncClient
) -> None:
    await fake.post("/_chaos", json={"seconds": 30})

    response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 502


async def test_a_provider_that_never_answers_becomes_a_504(
    fake_app: FastAPI, fake: AsyncClient
) -> None:
    await fake.put("/_behavior", json={"fail": "hang"})
    app = create_app(
        make_settings(upstream_total_timeout_seconds=0.2),
        catalog=fake_catalog(),
        upstream_transport=ASGITransport(app=fake_app),
        keys=StaticKeys(),
        usage_sink=MemorySink(),
        limiter=MemoryLimiter(),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://gateway", headers=auth()
        ) as client,
    ):
        response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


async def test_an_unreachable_provider_becomes_a_502() -> None:
    app = create_app(
        make_settings(),
        catalog=fake_catalog("http://127.0.0.1:1/v1"),
        keys=StaticKeys(),
        usage_sink=MemorySink(),
        limiter=MemoryLimiter(),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app), base_url="http://gateway", headers=auth()
        ) as client,
    ):
        response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 502
    assert "cannot connect" in response.json()["error"]["message"]


class BrokenProvider:
    name = "fake"

    async def chat_completion(self, body: dict[str, Any], request_id: str) -> ChatCompletion:
        raise RuntimeError("bug")


async def test_a_bug_becomes_a_500_in_the_openai_error_format(gateway_app: FastAPI) -> None:
    transport = ASGITransport(app=gateway_app, raise_app_exceptions=False)
    async with (
        gateway_app.router.lifespan_context(gateway_app),
        AsyncClient(transport=transport, base_url="http://gateway", headers=auth()) as client,
    ):
        providers: dict[str, Any] = {"fake": BrokenProvider()}
        gateway_app.state.router = Router(fake_catalog(), providers, StreamTimeouts(30, 15, 300))
        response = await client.post("/v1/chat/completions", json=CHAT)

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "bug" not in response.text
