import math
from collections.abc import Sequence
from dataclasses import dataclass


def percentile(values: Sequence[float], share: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    rank = math.ceil(share / 100 * len(ordered))
    return ordered[max(rank, 1) - 1]


@dataclass(frozen=True)
class Spread:
    p50: float
    p95: float
    p99: float

    @classmethod
    def of(cls, values: Sequence[float]) -> Spread:
        return cls(percentile(values, 50), percentile(values, 95), percentile(values, 99))


def in_flight(spans: Sequence[tuple[float, float]], start: float, end: float) -> float:
    covered = sum(max(0.0, min(finish, end) - max(begin, start)) for begin, finish in spans)
    return covered / (end - start)
