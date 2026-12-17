import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import BigInteger, ColumnElement, cast, func, insert, select
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from switchyard.db.models import UsageRecord
from switchyard.usage.entries import UsageEntry
from switchyard.usage.recorder import RejectedEntries

GroupBy = Literal["day", "model"]


@dataclass(frozen=True)
class UsageGroup:
    group: str
    requests: int
    errors: int
    cancelled: int
    limited: int
    fallbacks: int
    cache_hits: int
    semantic_hits: int
    estimated: int
    prompt_tokens: int
    completion_tokens: int
    cost_micro_usd: int
    reference_cost_micro_usd: int
    saved_micro_usd: int


def bucket(group_by: GroupBy) -> ColumnElement[str]:
    if group_by == "day":
        return func.to_char(func.timezone("UTC", UsageRecord.created_at), "YYYY-MM-DD")
    return UsageRecord.provider + "/" + UsageRecord.model


def total(column: Any) -> ColumnElement[int]:
    return func.coalesce(cast(func.sum(column), BigInteger), 0)


class UsageStore:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def insert_many(self, entries: Sequence[UsageEntry]) -> None:
        try:
            async with self.sessions.begin() as session:
                await session.execute(insert(UsageRecord), [asdict(entry) for entry in entries])
        except (IntegrityError, DataError) as error:
            raise RejectedEntries(str(error.orig)) from error

    async def summary(
        self,
        group_by: GroupBy,
        key_id: uuid.UUID | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[UsageGroup]:
        statement = (
            select(
                bucket(group_by).label("bucket"),
                func.count().label("requests"),
                func.count().filter(UsageRecord.status == "error").label("errors"),
                func.count().filter(UsageRecord.status == "cancelled").label("cancelled"),
                func.count().filter(UsageRecord.status == "limited").label("limited"),
                func.count().filter(UsageRecord.fallback_used).label("fallbacks"),
                func.count().filter(UsageRecord.cache == "hit").label("cache_hits"),
                func.count().filter(UsageRecord.cache == "semantic-hit").label("semantic_hits"),
                func.count().filter(UsageRecord.tokens_estimated).label("estimated"),
                total(UsageRecord.prompt_tokens).label("prompt_tokens"),
                total(UsageRecord.completion_tokens).label("completion_tokens"),
                total(UsageRecord.cost_micro_usd).label("cost_micro_usd"),
                total(UsageRecord.reference_cost_micro_usd).label("reference_cost_micro_usd"),
                total(UsageRecord.saved_micro_usd).label("saved_micro_usd"),
            )
            .group_by("bucket")
            .order_by("bucket")
        )
        if key_id is not None:
            statement = statement.where(UsageRecord.key_id == key_id)
        if start is not None:
            statement = statement.where(UsageRecord.created_at >= start)
        if end is not None:
            statement = statement.where(UsageRecord.created_at < end)
        async with self.sessions() as session:
            rows = (await session.execute(statement)).mappings()
            return [
                UsageGroup(group=row["bucket"], **{k: v for k, v in row.items() if k != "bucket"})
                for row in rows
            ]
