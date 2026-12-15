import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from switchyard.db.models import ApiKey
from switchyard.keys.records import KeyRecord
from switchyard.keys.secrets import generate_key, hash_key, visible_prefix


@dataclass(frozen=True)
class NewKey:
    name: str
    allowed_aliases: list[str]
    rpm_limit: int
    daily_token_limit: int
    max_concurrent_streams: int


class KeyStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def create(self, new: NewKey) -> tuple[ApiKey, str]:
        key = generate_key()
        row = ApiKey(
            name=new.name,
            key_prefix=visible_prefix(key),
            key_hash=hash_key(key),
            allowed_aliases=new.allowed_aliases,
            rpm_limit=new.rpm_limit,
            daily_token_limit=new.daily_token_limit,
            max_concurrent_streams=new.max_concurrent_streams,
        )
        async with self.sessions.begin() as session:
            session.add(row)
        return row, key

    async def list(self) -> Sequence[ApiKey]:
        async with self.sessions() as session:
            result = await session.scalars(select(ApiKey).order_by(ApiKey.id))
            return result.all()

    async def update(self, key_id: uuid.UUID, changes: dict[str, Any]) -> ApiKey | None:
        if not changes:
            return await self.get(key_id)
        statement = update(ApiKey).where(ApiKey.id == key_id).values(**changes).returning(ApiKey)
        async with self.sessions.begin() as session:
            return await session.scalar(statement)

    async def revoke(self, key_id: uuid.UUID) -> ApiKey | None:
        revoked_at = func.coalesce(ApiKey.revoked_at, func.now())
        return await self.update(key_id, {"revoked_at": revoked_at})

    async def get(self, key_id: uuid.UUID) -> ApiKey | None:
        async with self.sessions() as session:
            return await session.get(ApiKey, key_id)

    async def find(self, key_hash: str) -> KeyRecord | None:
        async with self.sessions() as session:
            row = await session.scalar(select(ApiKey).where(ApiKey.key_hash == key_hash))
            return None if row is None else KeyRecord.from_row(row)
