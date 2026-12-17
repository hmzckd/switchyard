import asyncio
import logging
import uuid
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.semantic import (
    SemanticCache,
    SemanticQuestion,
    cosine_distance,
    single_question,
)
from switchyard.providers.errors import UpstreamUnavailableError
from switchyard.routing.router import Route
from tests.support.cache import MemorySemanticStore
from tests.switchyard.test_cache_keys import route

ANSWER = CachedAnswer("fake", "sim-large", {"choices": []}, 25)
KEY = uuid.uuid7()


class Vectors:
    def __init__(self, vectors: dict[str, list[float]], delay: float = 0.0) -> None:
        self.vectors = vectors
        self.delay = delay
        self.failure: Exception | None = None
        self.calls = 0

    async def embed(self, text: str, request_id: str) -> list[float]:
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.failure is not None:
            raise self.failure
        return self.vectors[text]


class BrokenStore(MemorySemanticStore):
    async def nearest(
        self, key_id: uuid.UUID, alias: str, context: str, embedding: list[float]
    ) -> Any:
        raise OperationalError("select", {}, ConnectionRefusedError("connection refused"))


def semantic(
    embedder: Vectors,
    store: MemorySemanticStore | None = None,
    max_distance: float = 0.1,
    timeout_seconds: float = 1.0,
) -> SemanticCache:
    return SemanticCache(
        embedder,
        store or MemorySemanticStore(),
        aliases={"chat-smart"},
        max_distance=max_distance,
        timeout_seconds=timeout_seconds,
        ttl_seconds=3600,
    )


def question(cache: SemanticCache, text: str, on: Route | None = None) -> SemanticQuestion:
    body = {"messages": [{"role": "user", "content": text}], "temperature": 0}
    found = cache.question(on or route(), KEY, body, 64, "request-1")
    assert found is not None
    return found


ALONG = [1.0, 0.0]
CLOSE = [0.99, 0.141]
FAR = [0.0, 1.0]


async def test_the_nearest_question_within_the_limit_is_a_hit() -> None:
    cache = semantic(Vectors({"kept": ALONG, "close": CLOSE, "far": FAR}))
    kept = question(cache, "kept")
    await kept.lookup()
    await kept.keep(ANSWER)

    close = await question(cache, "close").lookup()
    far = await question(cache, "far").lookup()

    assert close is not None
    assert close.answer == ANSWER
    assert close.distance == pytest.approx(cosine_distance(ALONG, CLOSE))
    assert far is None


async def test_a_distance_exactly_at_the_limit_still_counts() -> None:
    limit = cosine_distance(ALONG, CLOSE)
    cache = semantic(Vectors({"kept": ALONG, "close": CLOSE}), max_distance=limit)
    kept = question(cache, "kept")
    await kept.lookup()
    await kept.keep(ANSWER)

    assert await question(cache, "close").lookup() is not None


async def test_nothing_is_kept_when_the_question_was_never_embedded() -> None:
    store = MemorySemanticStore()
    vectors = Vectors({"kept": ALONG})
    vectors.failure = UpstreamUnavailableError("fake", "connection refused")
    cache = semantic(vectors, store)

    kept = question(cache, "kept")
    assert await kept.lookup() is None
    await kept.keep(ANSWER)

    assert store.questions == []


async def test_an_embedding_failure_skips_the_cache_and_is_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    vectors = Vectors({"kept": ALONG})
    vectors.failure = UpstreamUnavailableError("fake", "connection refused")
    cache = semantic(vectors)

    with caplog.at_level(logging.WARNING, logger="switchyard.semantic"):
        first = await question(cache, "kept").lookup()
        second = await question(cache, "kept").lookup()
        vectors.failure = None
        third = await question(cache, "kept").lookup()

    assert (first, second, third) == (None, None, None)
    assert [r.getMessage().split(",")[0] for r in caplog.records] == [
        "semantic cache is unavailable",
        "semantic cache is available again",
    ]


async def test_a_slow_embedding_is_given_up_after_the_timeout() -> None:
    cache = semantic(Vectors({"kept": ALONG}, delay=5.0), timeout_seconds=0.05)
    started = asyncio.get_running_loop().time()

    found = await question(cache, "kept").lookup()

    assert found is None
    assert asyncio.get_running_loop().time() - started < 1


async def test_a_database_failure_skips_the_cache(caplog: pytest.LogCaptureFixture) -> None:
    cache = semantic(Vectors({"kept": ALONG}), BrokenStore())

    with caplog.at_level(logging.WARNING, logger="switchyard.semantic"):
        found = await question(cache, "kept").lookup()

    assert found is None
    [warning] = caplog.records
    assert "connection refused" in warning.getMessage()


def test_only_aliases_with_the_semantic_cache_get_a_question() -> None:
    cache = semantic(Vectors({}))
    body = {"messages": [{"role": "user", "content": "hi"}]}

    assert cache.question(route("cloud-sim"), KEY, body, 64, "request-1") is None
    assert cache.question(route("chat-smart"), KEY, body, 64, "request-1") is not None


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "assistant", "content": "hello"}],
        [{"role": "user", "content": "   "}],
        [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        [
            {"role": "user", "content": "I fly to Ankara."},
            {"role": "assistant", "content": "Have a good flight!"},
            {"role": "user", "content": "Will it rain?"},
        ],
        [{"role": "tool", "content": "{}"}, {"role": "user", "content": "and now?"}],
    ],
    ids=[
        "no messages",
        "no question",
        "blank question",
        "content parts",
        "answer last",
        "conversation",
        "tool result",
    ],
)
def test_only_a_single_question_can_be_matched(messages: list[dict[str, Any]]) -> None:
    assert single_question({"messages": messages}) is None


def test_a_single_question_keeps_its_instructions_in_the_context() -> None:
    body = {
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "Answer in one word."},
            {"role": "developer", "content": "Never mention prices."},
            {"role": "user", "name": "ayse", "content": "Will it rain?"},
        ],
    }

    found = single_question(body)

    assert found is not None
    text, context = found
    assert text == "Will it rain?"
    assert context == {
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "Answer in one word."},
            {"role": "developer", "content": "Never mention prices."},
            {"role": "user", "name": "ayse"},
        ],
    }


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [([1.0, 0.0], [1.0, 0.0], 0.0), ([1.0, 0.0], [0.0, 1.0], 1.0), ([1.0, 0.0], [-1.0, 0.0], 2.0)],
    ids=["same direction", "at right angles", "opposite"],
)
def test_cosine_distance(a: list[float], b: list[float], expected: float) -> None:
    assert cosine_distance(a, b) == pytest.approx(expected)
