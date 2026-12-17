import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal, Protocol

CacheStatus = Literal["hit", "semantic-hit", "miss", "bypass"]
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
