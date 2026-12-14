from typing import Any

from httpx2 import AsyncClient

from tests.support.sse import DONE, json_events, parse_events, streamed_text

CHAT: dict[str, Any] = {
    "model": "sim-large",
    "messages": [{"role": "user", "content": "where is the train"}],
}


async def test_streams_the_same_answer_as_the_non_streaming_call(client: AsyncClient) -> None:
    whole = await client.post("/v1/chat/completions", json=CHAT)
    streamed = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    assert streamed.status_code == 200
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert streamed.headers["x-switchyard-provider"] == "default"
    assert "x-request-id" in streamed.headers
    assert streamed_text(streamed.text) == whole.json()["choices"][0]["message"]["content"]
    assert parse_events(streamed.text)[-1] == DONE


async def test_hides_usage_when_the_client_did_not_ask(client: AsyncClient) -> None:
    response = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    assert all("usage" not in event for event in json_events(response.text))


async def test_shows_usage_when_the_client_asked(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/chat/completions",
        json={**CHAT, "stream": True, "stream_options": {"include_usage": True}},
    )

    last = json_events(response.text)[-1]
    assert last["choices"] == []
    assert last["usage"] == {"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}


async def test_provider_failures_before_the_first_token_are_plain_errors(
    client: AsyncClient, fake: AsyncClient
) -> None:
    await fake.put("/_behavior", json={"fail": "500"})

    response = await client.post("/v1/chat/completions", json={**CHAT, "stream": True})

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "upstream_error"
