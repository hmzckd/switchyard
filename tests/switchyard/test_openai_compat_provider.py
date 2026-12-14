import json
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from switchyard.errors import from_upstream
from switchyard.providers.errors import (
    UpstreamError,
    UpstreamProtocolError,
    UpstreamStatusError,
    UpstreamStreamError,
    UpstreamTimeoutError,
)
from switchyard.providers.openai_compat import OpenAICompatibleProvider

COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def provider_answering(
    status: int, content: bytes, seen: list[httpx2.Request], api_key: str | None = None
) -> OpenAICompatibleProvider:
    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status, content=content)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
    key = SecretStr(api_key) if api_key else None
    return OpenAICompatibleProvider("p", "http://upstream/v1/", key, client, 5.0)


async def test_posts_the_body_unchanged_with_the_request_id() -> None:
    seen: list[httpx2.Request] = []
    provider = provider_answering(200, json.dumps(COMPLETION).encode(), seen)
    body: dict[str, Any] = {"model": "m", "messages": [], "seed": 7}

    completion = await provider.chat_completion(body, "req-1")

    request = seen[0]
    assert str(request.url) == "http://upstream/v1/chat/completions"
    assert json.loads(request.content) == body
    assert request.headers["x-request-id"] == "req-1"
    assert "authorization" not in request.headers
    assert completion.usage is not None and completion.usage.total_tokens == 2


async def test_sends_the_provider_key_as_a_bearer_token() -> None:
    seen: list[httpx2.Request] = []
    provider = provider_answering(200, json.dumps(COMPLETION).encode(), seen, api_key="sk-up")

    await provider.chat_completion({"model": "m", "messages": []}, "req-1")

    assert seen[0].headers["authorization"] == "Bearer sk-up"
    assert "sk-up" not in repr(provider.api_key)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b'{"error": {"message": "context too long", "type": "x"}}', "context too long"),
        (b'{"error": "flat message"}', "flat message"),
        (b"plain text failure", "plain text failure"),
    ],
)
async def test_reads_the_error_message_from_common_shapes(content: bytes, message: str) -> None:
    provider = provider_answering(400, content, [])

    with pytest.raises(UpstreamStatusError) as caught:
        await provider.chat_completion({"model": "m", "messages": []}, "req-1")

    assert caught.value.status == 400
    assert caught.value.message == message


async def test_an_answer_without_choices_is_a_protocol_error() -> None:
    provider = provider_answering(200, b'{"id": "x"}', [])

    with pytest.raises(UpstreamProtocolError):
        await provider.chat_completion({"model": "m", "messages": []}, "req-1")


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (UpstreamStatusError("p", 400, "too long"), 400, "upstream_rejected_request"),
        (UpstreamStatusError("p", 401, "bad key"), 502, "upstream_error"),
        (UpstreamStatusError("p", 404, "no model"), 502, "upstream_error"),
        (UpstreamStatusError("p", 503, "busy"), 502, "upstream_error"),
        (UpstreamTimeoutError("p", "slow"), 504, "upstream_timeout"),
        (UpstreamProtocolError("p", "junk"), 502, "upstream_error"),
    ],
)
def test_maps_provider_failures_to_gateway_errors(
    error: UpstreamError, status: int, code: str
) -> None:
    mapped = from_upstream(error)

    assert (mapped.status, mapped.code) == (status, code)


SSE_OK = (
    b'data: {"choices": [{"delta": {"content": "hi"}}]}\n\n'
    b'data: {"choices": [], "usage": {"prompt_tokens": 1}}\n\n'
    b"data: [DONE]\n\n"
)


async def stream_all(provider: OpenAICompatibleProvider) -> list[dict[str, Any]]:
    return [chunk async for chunk in provider.stream_chat_completion({"model": "m"}, "req-1")]


async def test_streams_parsed_chunks_until_done() -> None:
    seen: list[httpx2.Request] = []
    chunks = await stream_all(provider_answering(200, SSE_OK, seen))

    assert chunks == [
        {"choices": [{"delta": {"content": "hi"}}]},
        {"choices": [], "usage": {"prompt_tokens": 1}},
    ]
    assert seen[0].headers["x-request-id"] == "req-1"


@pytest.mark.parametrize(
    ("status", "content", "error"),
    [
        (500, b'{"error": {"message": "boom"}}', UpstreamStatusError),
        (200, b'data: {"choices": []}\n\n', UpstreamStreamError),
        (200, b'data: {"error": {"message": "overloaded"}}\n\n', UpstreamStreamError),
        (200, b"data: not json\n\n", UpstreamProtocolError),
    ],
)
async def test_stream_failures_raise_upstream_errors(
    status: int, content: bytes, error: type[UpstreamError]
) -> None:
    with pytest.raises(error):
        await stream_all(provider_answering(status, content, []))
