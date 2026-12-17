import asyncio
import logging
import math
import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy.exc import SQLAlchemyError

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.fingerprint import fingerprint
from switchyard.errors import GatewayError
from switchyard.openai.schemas import EmbeddingRequest, EmbeddingResponse
from switchyard.providers.errors import UpstreamError, UpstreamProtocolError
from switchyard.routing.fallback import first_answer
from switchyard.routing.router import Candidate, Route, Router

logger = logging.getLogger("switchyard.semantic")

TROUBLE = (UpstreamError, GatewayError, TimeoutError, SQLAlchemyError, OSError)
INSTRUCTION_ROLES = {"system", "developer"}


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    length = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return max(1.0 - dot / length, 0.0) if length else 1.0


@dataclass(frozen=True)
class SemanticMatch:
    answer: CachedAnswer
    distance: float


class SemanticStore(Protocol):
    async def nearest(
        self, key_id: uuid.UUID, alias: str, context: str, embedding: list[float]
    ) -> SemanticMatch | None: ...

    async def keep(
        self,
        key_id: uuid.UUID,
        alias: str,
        context: str,
        question: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
    ) -> None: ...


class Embedder(Protocol):
    async def embed(self, text: str, request_id: str) -> list[float]: ...


class RouterEmbedder:
    def __init__(self, router: Router, alias: str, instruction: str = "") -> None:
        self.router = router
        self.alias = alias
        self.instruction = instruction

    async def embed(self, text: str, request_id: str) -> list[float]:
        route = self.router.route(self.alias, "embedding", {self.alias})
        request = EmbeddingRequest(model=self.alias, input=f"{self.instruction}{text}")

        async def attempt(candidate: Candidate) -> EmbeddingResponse:
            return await candidate.provider.embeddings(
                route.embedding_body(request, candidate), request_id
            )

        candidate, result = await first_answer(route, attempt, request_id)
        candidate.breaker.succeeded()
        vector = result.data[0].embedding if result.data else None
        if not isinstance(vector, list):
            raise UpstreamProtocolError(candidate.provider.name, "no embedding in the answer")
        return vector


def single_question(body: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    messages = body.get("messages") or []
    if not messages:
        return None
    *instructions, question = messages
    text = question.get("content")
    if question.get("role") != "user" or not isinstance(text, str) or not text.strip():
        return None
    if any(message.get("role") not in INSTRUCTION_ROLES for message in instructions):
        return None
    without_text = {name: value for name, value in question.items() if name != "content"}
    return text, {**body, "messages": [*instructions, without_text]}


@dataclass
class SemanticQuestion:
    cache: SemanticCache
    key_id: uuid.UUID
    alias: str
    context: str
    text: str
    request_id: str
    embedding: list[float] | None = None

    async def lookup(self) -> SemanticMatch | None:
        return await self.cache.lookup(self)

    async def keep(self, answer: CachedAnswer) -> None:
        await self.cache.keep(self, answer)


class SemanticCache:
    def __init__(
        self,
        embedder: Embedder,
        store: SemanticStore,
        aliases: Collection[str],
        max_distance: float,
        timeout_seconds: float,
        ttl_seconds: int,
        observe_distance: Callable[[str, float], None] | None = None,
    ) -> None:
        self.embedder = embedder
        self.observe_distance = observe_distance
        self.store = store
        self.aliases = frozenset(aliases)
        self.max_distance = max_distance
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self.failing = False

    def question(
        self,
        route: Route,
        key_id: uuid.UUID,
        body: dict[str, Any],
        max_tokens: int,
        request_id: str,
    ) -> SemanticQuestion | None:
        if route.alias not in self.aliases:
            return None
        found = single_question(body)
        if found is None:
            return None
        text, context = found
        digest = fingerprint(route, context, max_tokens)
        return SemanticQuestion(self, key_id, route.alias, digest, text, request_id)

    async def lookup(self, question: SemanticQuestion) -> SemanticMatch | None:
        try:
            async with asyncio.timeout(self.timeout_seconds):
                question.embedding = await self.embedder.embed(question.text, question.request_id)
                match = await self.store.nearest(
                    question.key_id, question.alias, question.context, question.embedding
                )
        except TROUBLE as error:
            self.unavailable(error)
            return None
        self.available()
        if match is not None and self.observe_distance is not None:
            self.observe_distance(question.alias, match.distance)
        if match is None or match.distance > self.max_distance:
            nearest = "none" if match is None else f"{match.distance:.4f}"
            logger.info(
                "semantic cache miss nearest=%s limit=%.4f alias=%s request_id=%s",
                nearest,
                self.max_distance,
                question.alias,
                question.request_id,
            )
            return None
        logger.info(
            "semantic cache hit distance=%.4f limit=%.4f alias=%s request_id=%s",
            match.distance,
            self.max_distance,
            question.alias,
            question.request_id,
        )
        return match

    async def keep(self, question: SemanticQuestion, answer: CachedAnswer) -> None:
        if question.embedding is None:
            return
        try:
            async with asyncio.timeout(self.timeout_seconds):
                await self.store.keep(
                    question.key_id,
                    question.alias,
                    question.context,
                    question.text,
                    question.embedding,
                    answer,
                    self.ttl_seconds,
                )
        except TROUBLE as error:
            self.unavailable(error)
            return
        self.available()

    def unavailable(self, error: BaseException) -> None:
        if not self.failing:
            self.failing = True
            reason = str(error) or type(error).__name__
            logger.warning("semantic cache is unavailable, requests skip it: %s", reason)

    def available(self) -> None:
        if self.failing:
            self.failing = False
            logger.warning("semantic cache is available again")
