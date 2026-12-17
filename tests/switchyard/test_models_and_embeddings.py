import openai
from httpx2 import AsyncClient

from tests.support.recording import RecordingTransport


async def test_lists_the_aliases_in_the_openai_format(client: AsyncClient) -> None:
    response = await client.get("/v1/models")

    assert response.status_code == 200
    body = response.json()
    assert body["object"] == "list"
    assert [model["id"] for model in body["data"]] == [
        "cloud-sim",
        "chat-smart",
        "faq",
        "broken",
        "embed",
    ]
    assert all(model["object"] == "model" for model in body["data"])
    assert all(model["owned_by"] == "switchyard" for model in body["data"])


async def test_embeds_through_an_alias(client: AsyncClient, upstream: RecordingTransport) -> None:
    response = await client.post("/v1/embeddings", json={"model": "embed", "input": ["a", "b"]})

    assert response.status_code == 200
    body = response.json()
    assert [item["index"] for item in body["data"]] == [0, 1]
    assert len(body["data"][0]["embedding"]) == 8
    assert body["usage"]["prompt_tokens"] == 2
    assert response.headers["x-switchyard-provider"] == "fake"
    assert response.headers["x-switchyard-model"] == "sim-embed"
    assert upstream.last_body() == {"model": "sim-embed", "input": ["a", "b"]}


async def test_a_chat_alias_cannot_embed(client: AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "cloud-sim", "input": "a"})

    assert response.status_code == 400
    assert response.json()["error"]["param"] == "model"


async def test_an_unknown_embedding_alias_is_a_404(client: AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "nope", "input": "a"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "model_not_found"


async def test_an_empty_input_is_rejected(client: AsyncClient) -> None:
    response = await client.post("/v1/embeddings", json={"model": "embed", "input": []})

    assert response.status_code == 400
    assert response.json()["error"]["param"] == "input"


async def test_the_official_client_lists_models_and_embeds(sdk: openai.AsyncOpenAI) -> None:
    models = [model.id async for model in sdk.models.list()]
    result = await sdk.embeddings.create(model="embed", input="where is the train")

    assert "chat-smart" in models
    assert len(result.data[0].embedding) == 8
