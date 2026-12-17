import uuid

from switchyard.cache.answers import CachedAnswer


class MemoryCache:
    def __init__(self) -> None:
        self.answers: dict[tuple[uuid.UUID, str], CachedAnswer] = {}
        self.lookups = 0

    async def get(self, key_id: uuid.UUID, digest: str) -> CachedAnswer | None:
        self.lookups += 1
        return self.answers.get((key_id, digest))

    async def put(self, key_id: uuid.UUID, digest: str, answer: CachedAnswer) -> None:
        self.answers[(key_id, digest)] = answer
