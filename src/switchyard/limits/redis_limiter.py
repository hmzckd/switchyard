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

from switchyard.limits.limiter import Decision, Reservation

logger = logging.getLogger("switchyard.limits")

WINDOW_SECONDS = 60
WINDOW_KEY_SECONDS = 120
DAY_SECONDS = 86_400
DAY_KEY_SECONDS = 2 * DAY_SECONDS
STREAM_RETRY_SECONDS = 1.0


def script(name: str) -> str:
    return files(__package__).joinpath(name).read_text()


RESERVE_TOKENS = script("reserve_tokens.lua")
OPEN_STREAM = script("open_stream.lua")


def connect(url: str, timeout_seconds: float) -> Redis:
    return Redis.from_url(
        url,
        socket_connect_timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
        retry=Retry(NoBackoff(), 0),
        decode_responses=True,
    )


def token_key(key_id: uuid.UUID, day: str) -> str:
    return f"sy:tok:{key_id}:{day}"


class RedisLimiter:
    def __init__(
        self,
        client: Redis,
        lease_seconds: float,
        clock: Callable[[], float] = time.time,
        on_fail_open: Callable[[], None] | None = None,
    ) -> None:
        self.client = client
        self.lease_seconds = lease_seconds
        self.clock = clock
        self.on_fail_open = on_fail_open
        self.reserve_tokens_script = client.register_script(RESERVE_TOKENS)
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

    async def reserve_tokens(self, key_id: uuid.UUID, limit: int, tokens: int) -> Decision | None:
        now = self.clock()
        day = time.strftime("%Y%m%d", time.gmtime(now))
        result = await self.guarded(
            self.reserve_tokens_script(
                keys=[token_key(key_id, day)], args=[tokens, limit, DAY_KEY_SECONDS]
            )
        )
        if result is None:
            return None
        reserved, used = (int(value) for value in result)
        return Decision(
            allowed=reserved == 1,
            limit=limit,
            remaining=max(limit - used, 0),
            reset_seconds=DAY_SECONDS - now % DAY_SECONDS,
            reservation=Reservation(key_id, day, tokens) if reserved == 1 else None,
        )

    async def settle_tokens(self, reservation: Reservation, used: int) -> None:
        difference = used - reservation.tokens
        if difference:
            key = token_key(reservation.key_id, reservation.day)
            await self.guarded(self.client.incrby(key, difference))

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
            if self.on_fail_open is not None:
                self.on_fail_open()
            if not self.failing:
                self.failing = True
                logger.warning("Redis is unreachable, requests pass without limits: %s", error)
            return None
        if self.failing:
            self.failing = False
            logger.warning("Redis is reachable again, limits apply")
        return result
