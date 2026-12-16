import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from importlib.resources import files

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from switchyard.limits.limiter import Decision

logger = logging.getLogger("switchyard.limits")

WINDOW_SECONDS = 60
WINDOW_KEY_SECONDS = 120
STREAM_RETRY_SECONDS = 1.0
OPEN_STREAM = files(__package__).joinpath("open_stream.lua").read_text()


def connect(url: str, timeout_seconds: float) -> Redis:
    return Redis.from_url(
        url,
        socket_connect_timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
        retry=Retry(NoBackoff(), 0),
        decode_responses=True,
    )


class RedisLimiter:
    def __init__(
        self,
        client: Redis,
        lease_seconds: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.lease_seconds = lease_seconds
        self.clock = clock
        self.open_stream_script = client.register_script(OPEN_STREAM)
        self.fail_open_total = 0
        self.failing = False

    async def count_request(self, key_id: uuid.UUID, limit: int) -> Decision | None:
        now = self.clock()
        key = f"sy:rpm:{key_id}:{int(now // WINDOW_SECONDS)}"
        used = await self.guarded(self.increment(key))
        if used is None:
            return None
        return Decision(
            allowed=used <= limit,
            limit=limit,
            remaining=max(limit - used, 0),
            reset_seconds=WINDOW_SECONDS - now % WINDOW_SECONDS,
        )

    async def increment(self, key: str) -> int:
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, WINDOW_KEY_SECONDS)
            used, _ = await pipe.execute()
        return int(used)

    async def open_stream(self, key_id: uuid.UUID, limit: int, request_id: str) -> Decision | None:
        now = self.clock()
        result = await self.guarded(
            self.open_stream_script(
                keys=[f"sy:streams:{key_id}"],
                args=[
                    now,
                    limit,
                    now + self.lease_seconds,
                    request_id,
                    math.ceil(self.lease_seconds),
                ],
            )
        )
        if result is None:
            return None
        admitted, open_streams = (int(value) for value in result)
        return Decision(
            allowed=admitted == 1,
            limit=limit,
            remaining=max(limit - open_streams, 0),
            reset_seconds=STREAM_RETRY_SECONDS,
        )

    async def close_stream(self, key_id: uuid.UUID, request_id: str) -> None:
        await self.guarded(self.client.zrem(f"sy:streams:{key_id}", request_id))

    async def guarded[T](self, operation: Awaitable[T]) -> T | None:
        try:
            result = await operation
        except (RedisError, OSError) as error:
            self.fail_open_total += 1
            if not self.failing:
                self.failing = True
                logger.warning("Redis is unreachable, requests pass without limits: %s", error)
            return None
        if self.failing:
            self.failing = False
            logger.warning("Redis is reachable again, limits apply")
        return result
