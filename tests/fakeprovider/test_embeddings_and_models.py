import math

from httpx2 import AsyncClient


async def test_embeddings_are_deterministic_unit_vectors(fake: AsyncClient) -> None:
    response = await fake.post(
        "/v1/embeddings", json={"model": "sim-embed", "input": ["red train", "blue train"]}
    )
    again = await fake.post("/v1/embeddings", json={"model": "sim-embed", "input": "red train"})

    body = response.json()
    first, second = (item["embedding"] for item in body["data"])
    assert len(first) == 8
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0)
    assert first != second
    assert again.json()["data"][0]["embedding"] == first
    assert body["usage"] == {"prompt_tokens": 4, "total_tokens": 4}


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_texts_that_share_words_get_close_vectors(fake: AsyncClient) -> None:
    texts = [
        "Which platform does the night train leave from?",
        "which platform does the NIGHT train leave from",
        "Which platform does the morning train leave from?",
        "Will it rain in Ankara tomorrow?",
    ]
    response = await fake.post("/v1/embeddings", json={"model": "sim-embed", "input": texts})

    question, same_words, one_word_changed, unrelated = (
        item["embedding"] for item in response.json()["data"]
    )
    assert math.isclose(cosine(question, same_words), 1.0)
    assert cosine(question, one_word_changed) > cosine(question, unrelated)


async def test_embeddings_reject_a_chat_model(fake: AsyncClient) -> None:
    response = await fake.post("/v1/embeddings", json={"model": "sim-large", "input": "x"})

    assert response.status_code == 404


async def test_lists_chat_and_embedding_models(fake: AsyncClient) -> None:
    response = await fake.get("/v1/models")

    ids = [model["id"] for model in response.json()["data"]]
    assert ids == ["sim-small", "sim-large", "sim-embed"]
