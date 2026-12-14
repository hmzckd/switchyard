import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from fakeprovider.app import create_app
from fakeprovider.config import FakeSettings

CHAT = {"model": "sim-large", "messages": [{"role": "user", "content": "hello"}]}


async def test_unknown_model_is_a_404_in_the_openai_error_format(fake: AsyncClient) -> None:
    response = await fake.post("/v1/chat/completions", json={**CHAT, "model": "gpt-9"})

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "message": "The model 'gpt-9' does not exist.",
            "type": "invalid_request_error",
            "param": None,
            "code": "model_not_found",
        }
    }


async def test_invalid_body_is_a_400_not_a_422(fake: AsyncClient) -> None:
    response = await fake.post("/v1/chat/completions", json={"model": "sim-large"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert "messages" in response.json()["error"]["message"]


@pytest.mark.parametrize(("mode", "status"), [("500", 500), ("429", 429)])
async def test_fail_header_returns_the_requested_error(
    fake: AsyncClient, mode: str, status: int
) -> None:
    response = await fake.post("/v1/chat/completions", json=CHAT, headers={"x-fake-fail": mode})

    assert response.status_code == status
    if status == 429:
        assert response.headers["retry-after"] == "1"


async def test_invalid_fake_header_is_a_400(fake: AsyncClient) -> None:
    response = await fake.post("/v1/chat/completions", json=CHAT, headers={"x-fake-fail": "boom"})

    assert response.status_code == 400


async def test_chaos_takes_the_provider_down_until_reset(fake: AsyncClient) -> None:
    await fake.post("/_chaos", json={"seconds": 30})

    down = await fake.post("/v1/chat/completions", json=CHAT)
    await fake.post("/_reset")
    up = await fake.post("/v1/chat/completions", json=CHAT)

    assert down.status_code == 503
    assert down.json()["error"]["code"] == "unavailable"
    assert up.status_code == 200


async def test_behavior_endpoint_changes_the_default_for_later_requests(
    fake: AsyncClient,
) -> None:
    changed = await fake.put("/_behavior", json={"completion_tokens": 3})
    response = await fake.post("/v1/chat/completions", json=CHAT)

    assert changed.json()["completion_tokens"] == 3
    assert response.json()["usage"]["completion_tokens"] == 3


@pytest.fixture
def keyed_app(fake_settings: FakeSettings) -> FastAPI:
    return create_app(fake_settings.model_copy(update={"api_key": "secret"}))


async def test_requires_the_api_key_when_one_is_set(keyed_app: FastAPI) -> None:
    transport = ASGITransport(app=keyed_app)
    async with AsyncClient(transport=transport, base_url="http://fake") as client:
        missing = await client.post("/v1/chat/completions", json=CHAT)
        wrong = await client.post(
            "/v1/chat/completions", json=CHAT, headers={"authorization": "Bearer nope"}
        )
        right = await client.post(
            "/v1/chat/completions", json=CHAT, headers={"authorization": "Bearer secret"}
        )

    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "invalid_api_key"
    assert wrong.status_code == 401
    assert right.status_code == 200
