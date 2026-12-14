from typing import Any

from httpx2 import AsyncClient

from tests.support.sse import DONE, json_events, parse_events, streamed_text


def chat(content: str, **extra: Any) -> dict[str, Any]:
    return {"model": "sim-large", "messages": [{"role": "user", "content": content}], **extra}


async def test_answers_in_the_openai_shape_with_usage(fake: AsyncClient) -> None:
    response = await fake.post("/v1/chat/completions", json=chat("where is the train"))

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "chat.completion"
    assert body["model"] == "sim-large"
    choice = body["choices"][0]
    assert choice["message"]["role"] == "assistant"
    assert len(choice["message"]["content"].split()) == 5
    assert choice["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}


async def test_the_same_prompt_always_gets_the_same_answer(fake: AsyncClient) -> None:
    first = await fake.post("/v1/chat/completions", json=chat("where is the train"))
    second = await fake.post("/v1/chat/completions", json=chat("where is the train"))
    other = await fake.post("/v1/chat/completions", json=chat("where is the station"))

    def content(response: Any) -> str:
        text: str = response.json()["choices"][0]["message"]["content"]
        return text

    assert content(first) == content(second)
    assert content(first) != content(other)


async def test_max_tokens_cuts_the_answer_with_finish_reason_length(fake: AsyncClient) -> None:
    response = await fake.post("/v1/chat/completions", json=chat("hello", max_tokens=2))

    body = response.json()
    assert body["usage"]["completion_tokens"] == 2
    assert body["choices"][0]["finish_reason"] == "length"


async def test_streams_server_sent_events_ending_with_done(fake: AsyncClient) -> None:
    whole = await fake.post("/v1/chat/completions", json=chat("hello"))
    response = await fake.post("/v1/chat/completions", json=chat("hello", stream=True))

    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_events(response.text)
    assert events[-1] == DONE
    chunks = json_events(response.text)
    assert chunks[0]["choices"][0]["delta"] == {"role": "assistant", "content": ""}
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert all("usage" not in chunk for chunk in chunks)
    assert streamed_text(response.text) == whole.json()["choices"][0]["message"]["content"]


async def test_streams_usage_in_a_last_chunk_only_when_asked(fake: AsyncClient) -> None:
    response = await fake.post(
        "/v1/chat/completions",
        json=chat("hello there", stream=True, stream_options={"include_usage": True}),
    )

    chunks = json_events(response.text)
    usage_chunk = chunks[-1]
    assert usage_chunk["choices"] == []
    assert usage_chunk["usage"] == {"prompt_tokens": 2, "completion_tokens": 5, "total_tokens": 7}
    assert all(chunk["usage"] is None for chunk in chunks[:-1])


async def test_accepts_content_as_a_list_of_text_parts(fake: AsyncClient) -> None:
    message = {"role": "user", "content": [{"type": "text", "text": "two words"}]}
    response = await fake.post(
        "/v1/chat/completions", json={"model": "sim-large", "messages": [message]}
    )

    assert response.json()["usage"]["prompt_tokens"] == 2


async def test_counts_generated_tokens(fake: AsyncClient) -> None:
    await fake.post("/v1/chat/completions", json=chat("hello"))
    await fake.post("/v1/chat/completions", json=chat("hello", stream=True))

    stats = (await fake.get("/_stats")).json()
    assert stats["chat_requests"] == 2
    assert stats["tokens_generated"] == 10
    assert stats["streams_started"] == 1
    assert stats["streams_completed"] == 1
