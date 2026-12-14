from collections.abc import AsyncIterator

import httpx2
import openai
import pytest
from fastapi import FastAPI


@pytest.fixture
async def sdk(gateway_app: FastAPI) -> AsyncIterator[openai.AsyncOpenAI]:
    async with gateway_app.router.lifespan_context(gateway_app):
        http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=gateway_app))
        async with openai.AsyncOpenAI(
            base_url="http://gateway/v1",
            api_key="not-checked-yet",
            http_client=http_client,
            max_retries=0,
        ) as client:
            yield client


async def test_the_official_client_gets_a_completion(sdk: openai.AsyncOpenAI) -> None:
    completion = await sdk.chat.completions.create(
        model="sim-large",
        messages=[{"role": "user", "content": "where is the train"}],
    )

    assert completion.choices[0].message.role == "assistant"
    assert completion.choices[0].message.content
    assert completion.usage is not None and completion.usage.completion_tokens == 5
    assert completion._request_id is not None and len(completion._request_id) == 32


async def test_the_official_client_understands_gateway_errors(sdk: openai.AsyncOpenAI) -> None:
    with pytest.raises(openai.InternalServerError) as caught:
        await sdk.chat.completions.create(
            model="gpt-9", messages=[{"role": "user", "content": "hi"}]
        )

    assert caught.value.status_code == 502
    assert caught.value.code == "upstream_error"


async def test_the_official_client_streams(sdk: openai.AsyncOpenAI) -> None:
    stream = await sdk.chat.completions.create(
        model="sim-large",
        messages=[{"role": "user", "content": "where is the train"}],
        stream=True,
        stream_options={"include_usage": True},
    )

    text = ""
    usage = None
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            text += chunk.choices[0].delta.content
        if chunk.usage is not None:
            usage = chunk.usage

    assert len(text.split()) == 5
    assert usage is not None and usage.completion_tokens == 5
