import asyncio
import uuid
from collections import Counter, defaultdict

from switchyard.limits.limiter import Decision, Reservation


class MemoryLimiter:
    def __init__(self, reset_seconds: float = 30.0, day_reset_seconds: float = 3600.0) -> None:
        self.reset_seconds = reset_seconds
        self.day_reset_seconds = day_reset_seconds
        self.requests: Counter[uuid.UUID] = Counter()
        self.tokens: Counter[uuid.UUID] = Counter()
        self.settled: list[tuple[Reservation, int]] = []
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

    async def reserve_tokens(self, key_id: uuid.UUID, limit: int, tokens: int) -> Decision | None:
        if self.down:
            return None
        used = self.tokens[key_id]
        if used + tokens > limit:
            return Decision(False, limit, max(limit - used, 0), self.day_reset_seconds)
        self.tokens[key_id] += tokens
        reservation = Reservation(key_id, "20261217", tokens)
        return Decision(
            True, limit, limit - self.tokens[key_id], self.day_reset_seconds, reservation
        )

    async def settle_tokens(self, reservation: Reservation, used: int) -> None:
        await asyncio.sleep(0.01)
        self.tokens[reservation.key_id] += used - reservation.tokens
        self.settled.append((reservation, used))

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
