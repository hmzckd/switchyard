import uuid
from dataclasses import dataclass
from typing import Protocol

from switchyard.db.models import ApiKey


@dataclass(frozen=True)
class KeyRecord:
    id: uuid.UUID
    name: str
    prefix: str
    allowed_aliases: frozenset[str]
    rpm_limit: int
    daily_token_limit: int
    max_concurrent_streams: int
    revoked: bool

    @classmethod
    def from_row(cls, row: ApiKey) -> KeyRecord:
        return cls(
            id=row.id,
            name=row.name,
            prefix=row.key_prefix,
            allowed_aliases=frozenset(row.allowed_aliases),
            rpm_limit=row.rpm_limit,
            daily_token_limit=row.daily_token_limit,
            max_concurrent_streams=row.max_concurrent_streams,
            revoked=row.revoked_at is not None,
        )


class KeyLookup(Protocol):
    async def find(self, key_hash: str) -> KeyRecord | None: ...
