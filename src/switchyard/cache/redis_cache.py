import logging
import uuid
from collections.abc import Awaitable

from redis.asyncio import Redis
from redis.exceptions import RedisError

from switchyard.cache.answers import CachedAnswer

logger = logging.getLogger("switchyard.cache")


def cache_key(key_id: uuid.UUID, digest: str) -> str:
    return f"sy:cache:{key_id}:{digest}"


class RedisCache:
    def __init__(self, client: Redis, ttl_seconds: int) -> None:
        self.client = client
        self.ttl_seconds = ttl_seconds
        self.failing = False

    async def get(self, key_id: uuid.UUID, digest: str) -> CachedAnswer | None:
        text = await self.guarded(self.client.get(cache_key(key_id, digest)))
        return None if text is None else CachedAnswer.from_json(text)

    async def put(self, key_id: uuid.UUID, digest: str, answer: CachedAnswer) -> None:
        await self.guarded(
            self.client.set(cache_key(key_id, digest), answer.to_json(), ex=self.ttl_seconds)
        )

    async def guarded[T](self, operation: Awaitable[T]) -> T | None:
        try:
            result = await operation
        except (RedisError, OSError) as error:
            if not self.failing:
                self.failing = True
                logger.warning("Redis is unreachable, answers are not cached: %s", error)
            return None
        if self.failing:
            self.failing = False
            logger.warning("Redis is reachable again, answers are cached")
        return result
