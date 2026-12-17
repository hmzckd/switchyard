import logging
import math
from collections.abc import Awaitable, Callable

from switchyard.errors import no_available_target
from switchyard.providers.errors import UpstreamError, UpstreamStatusError
from switchyard.routing.router import Candidate, Route

logger = logging.getLogger("switchyard.fallback")


def is_provider_failure(error: UpstreamError) -> bool:
    if isinstance(error, UpstreamStatusError):
        return error.status == 429 or error.status >= 500
    return True


async def first_answer[T](
    route: Route, attempt: Callable[[Candidate], Awaitable[T]], request_id: str
) -> tuple[Candidate, T]:
    failure: UpstreamError | None = None
    for candidate in route.candidates:
        if not candidate.breaker.allow():
            continue
        try:
            return candidate, await attempt(candidate)
        except UpstreamError as error:
            if not is_provider_failure(error):
                candidate.breaker.succeeded()
                raise
            candidate.breaker.failed()
            failure = error
            logger.warning(
                "target failed alias=%s target=%s error=%s request_id=%s",
                route.alias,
                candidate.label,
                error.message,
                request_id,
            )
    if failure is not None:
        raise failure
    wait = min(candidate.breaker.seconds_until_trial() for candidate in route.candidates)
    raise no_available_target(route.alias, max(math.ceil(wait), 1))
