import math
import uuid
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from fakeprovider.config import FakeSettings
from switchyard.cache.answers import CachedAnswer
from switchyard.cache.semantic_store import PostgresSemanticStore
from switchyard.db.models import EMBEDDING_DIMENSIONS, SemanticCacheEntry
from switchyard.keys.store import KeyStore, NewKey
from tests.support.keys import ADMIN_KEY, auth
from tests.support.polling import eventually

ANSWER = CachedAnswer(
    "fake",
    "sim-large",
    {"id": "chatcmpl-1", "choices": [{"index": 0, "message": {"content": "Peron 4"}}]},
    205,
)


@pytest.fixture
def fake_settings() -> FakeSettings:
    return FakeSettings(
        _env_file=None,
        first_token_delay_ms=0,
        tokens_per_second=0,
        completion_tokens=5,
        embedding_dimensions=EMBEDDING_DIMENSIONS,
    )


@pytest.fixture
def semantic_store(store: KeyStore) -> PostgresSemanticStore:
    return PostgresSemanticStore(store.sessions)


def unit(*values: float) -> list[float]:
    vector = [*values, *[0.0] * (EMBEDDING_DIMENSIONS - len(values))]
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]


async def new_key_id(store: KeyStore) -> uuid.UUID:
    row, _ = await store.create(
        NewKey(
            name="team",
            allowed_aliases=["faq"],
            rpm_limit=60,
            daily_token_limit=200_000,
            max_concurrent_streams=4,
        )
    )
    return row.id


async def keep(
    semantic_store: PostgresSemanticStore,
    key_id: uuid.UUID,
    embedding: list[float],
    context: str = "c1",
    alias: str = "faq",
) -> None:
    await semantic_store.keep(key_id, alias, context, "question", embedding, ANSWER, 3600)


async def test_the_nearest_kept_question_comes_back_with_its_distance(
    store: KeyStore, semantic_store: PostgresSemanticStore
) -> None:
    key_id = await new_key_id(store)
    await keep(semantic_store, key_id, unit(1, 0))
    await keep(semantic_store, key_id, unit(0, 1))

    match = await semantic_store.nearest(key_id, "faq", "c1", unit(1, 0.1))

    assert match is not None
    assert match.answer == ANSWER
    assert match.distance == pytest.approx(1 - 1 / math.sqrt(1.01), abs=1e-6)


@pytest.mark.parametrize(
    "where",
    [{"alias": "other"}, {"context": "c2"}, {"key": "other"}],
    ids=["alias", "context", "key"],
)
async def test_only_the_same_key_alias_and_context_are_searched(
    store: KeyStore, semantic_store: PostgresSemanticStore, where: dict[str, str]
) -> None:
    key_id = await new_key_id(store)
    await keep(semantic_store, key_id, unit(1, 0))
    other_key = await new_key_id(store) if "key" in where else key_id

    match = await semantic_store.nearest(
        other_key, where.get("alias", "faq"), where.get("context", "c1"), unit(1, 0)
    )

    assert match is None


async def test_an_expired_question_is_not_found_and_is_cleaned_up_later(
    store: KeyStore, semantic_store: PostgresSemanticStore, engine: AsyncEngine
) -> None:
    key_id = await new_key_id(store)
    await keep(semantic_store, key_id, unit(1, 0))
    async with engine.begin() as connection:
        await connection.execute(
            update(SemanticCacheEntry).values(expires_at=text("now() - interval '1 second'"))
        )

    expired = await semantic_store.nearest(key_id, "faq", "c1", unit(1, 0))
    await keep(semantic_store, key_id, unit(0, 1))

    assert expired is None
    async with engine.connect() as connection:
        rows = (await connection.execute(text("select count(*) from semantic_cache"))).scalar()
    assert rows == 1


async def test_a_question_is_kept_for_the_ttl(
    store: KeyStore, semantic_store: PostgresSemanticStore, engine: AsyncEngine
) -> None:
    key_id = await new_key_id(store)
    await keep(semantic_store, key_id, unit(1, 0))

    async with engine.connect() as connection:
        seconds = (
            await connection.execute(
                text("select extract(epoch from expires_at - created_at) from semantic_cache")
            )
        ).scalar()
    assert seconds == pytest.approx(3600, abs=1)


async def test_an_embedding_of_another_size_is_refused(
    store: KeyStore, semantic_store: PostgresSemanticStore
) -> None:
    key_id = await new_key_id(store)

    with pytest.raises(DBAPIError, match="1024"):
        await keep(semantic_store, key_id, [1.0, 0.0])


async def test_the_embedding_column_has_an_hnsw_index(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        definition = (
            await connection.execute(
                text(
                    "select indexdef from pg_indexes "
                    "where indexname = 'ix_semantic_cache_embedding'"
                )
            )
        ).scalar()

    assert definition is not None
    assert "USING hnsw (embedding vector_cosine_ops)" in definition


async def test_a_reworded_question_is_answered_from_postgres(client: AsyncClient) -> None:
    created = await client.post(
        "/admin/keys",
        json={"name": "team", "allowed_aliases": ["faq"]},
        headers=auth(ADMIN_KEY),
    )
    headers = auth(created.json()["key"])

    def asked(content: str) -> dict[str, Any]:
        return {
            "model": "faq",
            "temperature": 0,
            "messages": [{"role": "user", "content": content}],
        }

    first = await client.post(
        "/v1/chat/completions", json=asked("Which platform is the night train on?"), headers=headers
    )
    again = await client.post(
        "/v1/chat/completions", json=asked("which platform is the NIGHT train on"), headers=headers
    )

    assert first.headers["x-switchyard-cache"] == "miss"
    assert again.headers["x-switchyard-cache"] == "semantic-hit"
    assert again.json()["choices"] == first.json()["choices"]

    async def both_written() -> bool:
        response = await client.get("/admin/usage", headers=auth(ADMIN_KEY))
        requests: int = response.json()["total"]["requests"]
        return requests == 2

    await eventually(both_written)
    total = (await client.get("/admin/usage", headers=auth(ADMIN_KEY))).json()["total"]
    assert (total["cache_hits"], total["semantic_hits"]) == (0, 1)
    assert total["saved_usd"] == total["cost_usd"]
