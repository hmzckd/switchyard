import math
from typing import Annotated

from fastapi import Depends, Request

from switchyard.errors import rate_limited
from switchyard.keys.records import KeyRecord
from switchyard.limits.limiter import Decision, Limiter
from switchyard.usage.meter import Meter


def get_limiter(request: Request) -> Limiter:
    limiter: Limiter = request.app.state.limiter
    return limiter


LimiterDep = Annotated[Limiter, Depends(get_limiter)]


def duration(seconds: float) -> str:
    minutes, rest = divmod(max(math.ceil(seconds), 1), 60)
    return f"{minutes}m{rest}s" if minutes else f"{rest}s"


def request_headers(decision: Decision) -> dict[str, str]:
    return {
        "x-ratelimit-limit-requests": str(decision.limit),
        "x-ratelimit-remaining-requests": str(decision.remaining),
        "x-ratelimit-reset-requests": duration(decision.reset_seconds),
    }


def retry_after(decision: Decision) -> str:
    return str(max(math.ceil(decision.reset_seconds), 1))


async def count_request(limiter: Limiter, caller: KeyRecord, meter: Meter) -> dict[str, str]:
    decision = await limiter.count_request(caller.id, caller.rpm_limit)
    if decision is None:
        return {}
    headers = request_headers(decision)
    if not decision.allowed:
        await meter.finish("limited")
        raise rate_limited(
            "requests_per_minute",
            f"Rate limit reached: this API key may send {decision.limit} requests per minute.",
            {**headers, "retry-after": retry_after(decision)},
        )
    return headers


async def open_stream(
    limiter: Limiter,
    caller: KeyRecord,
    request_id: str,
    meter: Meter,
    headers: dict[str, str],
) -> None:
    decision = await limiter.open_stream(caller.id, caller.max_concurrent_streams, request_id)
    if decision is None or decision.allowed:
        return
    await meter.finish("limited")
    raise rate_limited(
        "concurrent_streams",
        f"Too many open streams: this API key may keep {decision.limit} streams open at once.",
        {
            **headers,
            "x-ratelimit-limit-streams": str(decision.limit),
            "x-ratelimit-remaining-streams": str(decision.remaining),
            "retry-after": retry_after(decision),
        },
    )
