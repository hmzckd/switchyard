import logging
import time
from collections.abc import Callable
from typing import Literal

logger = logging.getLogger("switchyard.breaker")

State = Literal["closed", "open", "half_open"]


class Breaker:
    def __init__(
        self,
        target: str,
        failure_threshold: int = 5,
        open_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.target = target
        self.failure_threshold = failure_threshold
        self.open_seconds = open_seconds
        self.clock = clock
        self.state: State = "closed"
        self.failures = 0
        self.since = 0.0

    def allow(self) -> bool:
        if self.state == "closed":
            return True
        if self.seconds_until_trial() > 0:
            return False
        if self.state == "open":
            logger.warning("breaker half-open target=%s, sending one trial request", self.target)
        self.state = "half_open"
        self.since = self.clock()
        return True

    def succeeded(self) -> None:
        if self.state != "closed":
            logger.warning("breaker closed target=%s", self.target)
        self.state = "closed"
        self.failures = 0

    def failed(self) -> None:
        self.failures += 1
        if self.state == "half_open":
            self.trip("the trial request failed")
        elif self.state == "closed" and self.failures >= self.failure_threshold:
            self.trip(f"{self.failures} failures in a row")

    def trip(self, reason: str) -> None:
        self.state = "open"
        self.since = self.clock()
        logger.warning(
            "breaker open target=%s for %.0f s, %s", self.target, self.open_seconds, reason
        )

    def seconds_until_trial(self) -> float:
        if self.state == "closed":
            return 0.0
        return max(self.since + self.open_seconds - self.clock(), 0.0)
