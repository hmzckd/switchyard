import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

CacheStatus = Literal["hit", "miss", "bypass"]
NOT_REPLAYABLE = ("tools", "functions", "logprobs")


@dataclass(frozen=True)
class CachedAnswer:
    provider: str
    model: str
    completion: dict[str, Any]
    cost_micro_usd: int

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str | bytes) -> CachedAnswer:
        return cls(**json.loads(text))

    def headers(self) -> dict[str, str]:
        return {"x-switchyard-provider": self.provider, "x-switchyard-model": self.model}

    def fresh_completion(self) -> dict[str, Any]:
        return {
            **self.completion,
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "created": int(time.time()),
        }


class AnswerCache(Protocol):
    async def get(self, key_id: uuid.UUID, digest: str) -> CachedAnswer | None: ...

    async def put(self, key_id: uuid.UUID, digest: str, answer: CachedAnswer) -> None: ...


def wants_cache(headers: Mapping[str, str], body: dict[str, Any]) -> bool:
    if headers.get("x-switchyard-cache", "").lower() == "no-store":
        return False
    if any(body.get(name) for name in NOT_REPLAYABLE):
        return False
    return body.get("temperature") == 0


@dataclass(frozen=True)
class CacheSlot:
    cache: AnswerCache
    key_id: uuid.UUID
    digest: str

    async def lookup(self) -> CachedAnswer | None:
        return await self.cache.get(self.key_id, self.digest)

    async def keep(
        self, provider: str, model: str, completion: dict[str, Any], cost_micro_usd: int
    ) -> None:
        answer = CachedAnswer(provider, model, completion, cost_micro_usd)
        await self.cache.put(self.key_id, self.digest, answer)
