import uuid
from dataclasses import dataclass
from typing import Any

from switchyard.cache.answers import AnswerCache, CachedAnswer, CacheStatus
from switchyard.cache.semantic import SemanticQuestion


@dataclass(frozen=True)
class Found:
    answer: CachedAnswer
    status: CacheStatus
    distance: float | None = None

    def headers(self) -> dict[str, str]:
        headers = {**self.answer.headers(), "x-switchyard-cache": self.status}
        if self.distance is not None:
            headers["x-switchyard-cache-distance"] = f"{self.distance:.4f}"
        return headers


@dataclass(frozen=True)
class CacheSlot:
    cache: AnswerCache
    key_id: uuid.UUID
    digest: str
    question: SemanticQuestion | None = None

    async def lookup(self) -> Found | None:
        answer = await self.cache.get(self.key_id, self.digest)
        if answer is not None:
            return Found(answer, "hit")
        if self.question is None:
            return None
        match = await self.question.lookup()
        if match is None:
            return None
        return Found(match.answer, "semantic-hit", match.distance)

    async def keep(
        self, provider: str, model: str, completion: dict[str, Any], cost_micro_usd: int
    ) -> None:
        answer = CachedAnswer(provider, model, completion, cost_micro_usd)
        await self.cache.put(self.key_id, self.digest, answer)
        if self.question is not None:
            await self.question.keep(answer)
