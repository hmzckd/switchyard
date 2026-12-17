import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Reservation:
    key_id: uuid.UUID
    day: str
    tokens: int


@dataclass(frozen=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: float
    reservation: Reservation | None = None


class Limiter(Protocol):
    async def count_request(self, key_id: uuid.UUID, limit: int) -> Decision | None: ...

    async def reserve_tokens(
        self, key_id: uuid.UUID, limit: int, tokens: int
    ) -> Decision | None: ...

    async def settle_tokens(self, reservation: Reservation, used: int) -> None: ...

    async def open_stream(
        self, key_id: uuid.UUID, limit: int, request_id: str
    ) -> Decision | None: ...

    async def close_stream(self, key_id: uuid.UUID, request_id: str) -> None: ...
