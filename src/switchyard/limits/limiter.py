import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: float


class Limiter(Protocol):
    async def count_request(self, key_id: uuid.UUID, limit: int) -> Decision | None: ...

    async def open_stream(
        self, key_id: uuid.UUID, limit: int, request_id: str
    ) -> Decision | None: ...

    async def close_stream(self, key_id: uuid.UUID, request_id: str) -> None: ...
