import uuid
from dataclasses import asdict
from datetime import timedelta

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.semantic import SemanticMatch
from switchyard.db.models import SemanticCacheEntry

EXPIRED_ROWS_PER_INSERT = 100


class PostgresSemanticStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def nearest(
        self, key_id: uuid.UUID, alias: str, context: str, embedding: list[float]
    ) -> SemanticMatch | None:
        distance = SemanticCacheEntry.embedding.cosine_distance(embedding)
        statement = (
            select(SemanticCacheEntry.answer, distance.label("distance"))
            .where(
                SemanticCacheEntry.key_id == key_id,
                SemanticCacheEntry.alias == alias,
                SemanticCacheEntry.context_hash == context,
                SemanticCacheEntry.expires_at > func.now(),
            )
            .order_by(distance)
            .limit(1)
        )
        async with self.sessions() as session:
            row = (await session.execute(statement)).first()
        if row is None:
            return None
        return SemanticMatch(CachedAnswer(**row.answer), max(float(row.distance), 0.0))

    async def keep(
        self,
        key_id: uuid.UUID,
        alias: str,
        context: str,
        question: str,
        embedding: list[float],
        answer: CachedAnswer,
        ttl_seconds: int,
    ) -> None:
        expired = (
            select(SemanticCacheEntry.id)
            .where(SemanticCacheEntry.expires_at <= func.now())
            .limit(EXPIRED_ROWS_PER_INSERT)
        )
        async with self.sessions.begin() as session:
            await session.execute(
                delete(SemanticCacheEntry).where(SemanticCacheEntry.id.in_(expired))
            )
            await session.execute(
                insert(SemanticCacheEntry).values(
                    id=uuid.uuid7(),
                    key_id=key_id,
                    alias=alias,
                    context_hash=context,
                    question=question,
                    embedding=embedding,
                    answer=asdict(answer),
                    expires_at=func.now() + timedelta(seconds=ttl_seconds),
                )
            )
