import asyncio
import uuid
from collections import Counter, defaultdict

from switchyard.limits.limiter import Decision


class MemoryLimiter:
    def __init__(self, reset_seconds: float = 30.0) -> None:
        self.reset_seconds = reset_seconds
        self.requests: Counter[uuid.UUID] = Counter()
        self.streams: defaultdict[uuid.UUID, set[str]] = defaultdict(set)
        self.opened: list[str] = []
        self.closed: list[str] = []
        self.down = False

    async def count_request(self, key_id: uuid.UUID, limit: int) -> Decision | None:
        if self.down:
            return None
        self.requests[key_id] += 1
        used = self.requests[key_id]
        return Decision(used <= limit, limit, max(limit - used, 0), self.reset_seconds)

    async def open_stream(self, key_id: uuid.UUID, limit: int, request_id: str) -> Decision | None:
        if self.down:
            return None
        open_streams = self.streams[key_id]
        if len(open_streams) >= limit:
            return Decision(False, limit, 0, 1.0)
        open_streams.add(request_id)
        self.opened.append(request_id)
        return Decision(True, limit, limit - len(open_streams), 1.0)

    async def close_stream(self, key_id: uuid.UUID, request_id: str) -> None:
        await asyncio.sleep(0.01)
        self.streams[key_id].discard(request_id)
        self.closed.append(request_id)
