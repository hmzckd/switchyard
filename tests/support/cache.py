import uuid
from dataclasses import dataclass

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.semantic import SemanticMatch, cosine_distance


class MemoryCache:
    def __init__(self) -> None:
        self.answers: dict[tuple[uuid.UUID, str], CachedAnswer] = {}
        self.lookups = 0

    async def get(self, key_id: uuid.UUID, digest: str) -> CachedAnswer | None:
        self.lookups += 1
        return self.answers.get((key_id, digest))

    async def put(self, key_id: uuid.UUID, digest: str, answer: CachedAnswer) -> None:
        self.answers[(key_id, digest)] = answer


@dataclass(frozen=True)
class StoredQuestion:
    key_id: uuid.UUID
    alias: str
    context: str
    question: str
    embedding: list[float]
    answer: CachedAnswer
    ttl_seconds: int


class MemorySemanticStore:
    def __init__(self) -> None:
        self.questions: list[StoredQuestion] = []
        self.lookups = 0

    async def nearest(
        self, key_id: uuid.UUID, alias: str, context: str, embedding: list[float]
    ) -> SemanticMatch | None:
        self.lookups += 1
        distances = [
            (cosine_distance(stored.embedding, embedding), stored)
            for stored in self.questions
            if (stored.key_id, stored.alias, stored.context) == (key_id, alias, context)
        ]
        if not distances:
            return None
        distance, stored = min(distances, key=lambda pair: pair[0])
        return SemanticMatch(stored.answer, distance)

    async def keep(
        self,
        key_id: uuid.UUID,
        alias: str,
        context: str,
        question: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
    ) -> None:
        self.questions.append(
            StoredQuestion(key_id, alias, context, question, embedding, answer, ttl_seconds)
        )
