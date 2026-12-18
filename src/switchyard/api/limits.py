import math
from typing import Annotated, NoReturn

from fastapi import Depends, Request

from switchyard.errors import rate_limited
from switchyard.keys.records import KeyRecord
from switchyard.limits.limiter import Decision, Limiter, Reservation
from switchyard.usage.meter import Meter


async def get_limiter(request: Request) -> Limiter:
    limiter: Limiter = request.app.state.limiter
    return limiter


LimiterDep = Annotated[Limiter, Depends(get_limiter)]


def duration(seconds: float) -> str:
    hours, rest = divmod(max(math.ceil(seconds), 1), 3600)
    minutes, rest = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes}m{rest}s"
    return f"{minutes}m{rest}s" if minutes else f"{rest}s"


def limit_headers(unit: str, decision: Decision) -> dict[str, str]:
    return {
        f"x-ratelimit-limit-{unit}": str(decision.limit),
        f"x-ratelimit-remaining-{unit}": str(decision.remaining),
        f"x-ratelimit-reset-{unit}": duration(decision.reset_seconds),
    }


def retry_after(decision: Decision) -> str:
    return str(max(math.ceil(decision.reset_seconds), 1))


class Quota:
    def __init__(self, limiter: Limiter, caller: KeyRecord, request_id: str, meter: Meter) -> None:
        self.limiter = limiter
        self.caller = caller
        self.request_id = request_id
        self.meter = meter
        self.headers: dict[str, str] = {}
        self.reservation: Reservation | None = None
        self.holds_stream = False

    async def admit(self, tokens: int, stream: bool) -> None:
        await self.count_request()
        await self.hold(tokens, stream)

    async def hold(self, tokens: int, stream: bool) -> None:
        await self.reserve(tokens)
        if stream:
            await self.open_stream()

    async def count_request(self) -> None:
        decision = await self.limiter.count_request(self.caller.id, self.caller.rpm_limit)
        if decision is None:
            return
        self.headers |= limit_headers("requests", decision)
        if not decision.allowed:
            await self.refuse(
                "requests_per_minute",
                f"Rate limit reached: this API key may send {decision.limit} requests per minute.",
                decision,
            )

    async def reserve(self, tokens: int) -> None:
        decision = await self.limiter.reserve_tokens(
            self.caller.id, self.caller.daily_token_limit, tokens
        )
        if decision is None:
            return
        self.headers |= limit_headers("tokens", decision)
        if not decision.allowed:
            await self.refuse(
                "tokens_per_day",
                f"Daily token budget reached: this request may use up to {tokens} tokens, and "
                f"this API key has {decision.remaining} of {decision.limit} left today (UTC).",
                decision,
            )
        self.reservation = decision.reservation

    async def open_stream(self) -> None:
        decision = await self.limiter.open_stream(
            self.caller.id, self.caller.max_concurrent_streams, self.request_id
        )
        if decision is None:
            return
        if not decision.allowed:
            self.headers |= {
                "x-ratelimit-limit-streams": str(decision.limit),
                "x-ratelimit-remaining-streams": str(decision.remaining),
            }
            await self.refuse(
                "concurrent_streams",
                f"Too many open streams: this API key may keep {decision.limit} streams open "
                "at once.",
                decision,
            )
        self.holds_stream = True

    async def refuse(self, code: str, message: str, decision: Decision) -> NoReturn:
        await self.meter.finish("limited")
        await self.release(used_tokens=0)
        raise rate_limited(code, message, {**self.headers, "retry-after": retry_after(decision)})

    async def release(self, used_tokens: int) -> None:
        if self.holds_stream:
            self.holds_stream = False
            await self.limiter.close_stream(self.caller.id, self.request_id)
        if self.reservation is not None:
            reservation, self.reservation = self.reservation, None
            await self.limiter.settle_tokens(reservation, used_tokens)
