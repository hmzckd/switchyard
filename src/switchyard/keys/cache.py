import time
import uuid
from collections.abc import Callable

from switchyard.keys.records import KeyLookup, KeyRecord


class KeyCache:
    def __init__(
        self,
        lookup: KeyLookup,
        ttl_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.lookup = lookup
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self.entries: dict[str, tuple[float, KeyRecord]] = {}

    async def find(self, key_hash: str) -> KeyRecord | None:
        now = self.clock()
        cached = self.entries.get(key_hash)
        if cached is not None and cached[0] > now:
            return cached[1]
        record = await self.lookup.find(key_hash)
        if record is None:
            self.entries.pop(key_hash, None)
            return None
        self.entries[key_hash] = (now + self.ttl_seconds, record)
        return record

    def forget(self, key_id: uuid.UUID) -> None:
        stale = [h for h, (_, record) in self.entries.items() if record.id == key_id]
        for key_hash in stale:
            del self.entries[key_hash]
