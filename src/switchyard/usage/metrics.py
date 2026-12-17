from collections.abc import AsyncGenerator, Iterable
from contextlib import aclosing

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    PlatformCollector,
    ProcessCollector,
)
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from switchyard.routing.router import Router, label
from switchyard.usage.entries import UsageEntry

TARGET = ("alias", "provider", "model")
TTFT_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0)
DURATION_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0)
DISTANCE_BUCKETS = (0.02, 0.04, 0.06, 0.08, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0)


class BreakerStates(Collector):
    def __init__(self, router: Router) -> None:
        self.router = router

    def collect(self) -> Iterable[Metric]:
        family = GaugeMetricFamily(
            "switchyard_breaker_open",
            "1 while the circuit breaker of a target is open or sending its trial request.",
            labels=["provider", "model"],
        )
        targets = {
            label(target): target
            for alias in self.router.catalog.aliases.values()
            for target in alias.targets
        }
        for name, target in sorted(targets.items()):
            state = self.router.breakers[name].state
            family.add_metric([target.provider, target.model], 0.0 if state == "closed" else 1.0)
        yield family


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        ProcessCollector(registry=self.registry)
        PlatformCollector(registry=self.registry)
        self.requests = Counter(
            "switchyard_requests",
            "Model requests by the target that answered and how they ended.",
            [*TARGET, "status"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "switchyard_request_duration_seconds",
            "Time from the request to the last byte of the answer.",
            [*TARGET, "status"],
            buckets=DURATION_BUCKETS,
            registry=self.registry,
        )
        self.ttft = Histogram(
            "switchyard_ttft_seconds",
            "Time to the first token of a streamed answer.",
            TARGET,
            buckets=TTFT_BUCKETS,
            registry=self.registry,
        )
        self.tokens = Counter(
            "switchyard_tokens",
            "Prompt and completion tokens.",
            [*TARGET, "direction"],
            registry=self.registry,
        )
        self.cache = Counter(
            "switchyard_cache",
            "Requests by what the cache did: hit, semantic-hit, miss or bypass.",
            ["alias", "result"],
            registry=self.registry,
        )
        self.fallbacks = Counter(
            "switchyard_fallback",
            "Requests answered by a target after the first one.",
            TARGET,
            registry=self.registry,
        )
        self.open_streams = Gauge(
            "switchyard_open_streams",
            "Streams the gateway is relaying from a provider right now.",
            ["alias"],
            registry=self.registry,
        )
        self.limiter_fail_open = Counter(
            "switchyard_limiter_fail_open",
            "Limit checks skipped because Redis did not answer.",
            registry=self.registry,
        )
        self.semantic_distance = Histogram(
            "switchyard_semantic_distance",
            "Cosine distance to the nearest stored question in each semantic cache lookup.",
            ["alias"],
            buckets=DISTANCE_BUCKETS,
            registry=self.registry,
        )

    def watch(self, router: Router) -> None:
        self.registry.register(BreakerStates(router))

    def observe(self, entry: UsageEntry) -> None:
        target = (entry.alias, entry.provider, entry.model)
        self.requests.labels(*target, entry.status).inc()
        self.duration.labels(*target, entry.status).observe(entry.duration_ms / 1000)
        if entry.ttft_ms is not None:
            self.ttft.labels(*target).observe(entry.ttft_ms / 1000)
        if entry.prompt_tokens:
            self.tokens.labels(*target, "prompt").inc(entry.prompt_tokens)
        if entry.completion_tokens:
            self.tokens.labels(*target, "completion").inc(entry.completion_tokens)
        self.cache.labels(entry.alias, entry.cache).inc()
        if entry.fallback_used:
            self.fallbacks.labels(*target).inc()

    def redis_failed(self) -> None:
        self.limiter_fail_open.inc()

    def nearest_distance(self, alias: str, distance: float) -> None:
        self.semantic_distance.labels(alias).observe(distance)

    async def relayed(self, alias: str, events: AsyncGenerator[str]) -> AsyncGenerator[str]:
        streams = self.open_streams.labels(alias)
        streams.inc()
        try:
            async with aclosing(events):
                async for event in events:
                    yield event
        finally:
            streams.dec()
