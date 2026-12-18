import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any

import httpx2
from prometheus_client.parser import text_string_to_metric_families

from loadtest.stats import Spread, percentile

if sys.platform != "win32":
    import uvloop

Clock = Callable[[], float]

TOPICS = [
    "a load balancer",
    "a circuit breaker",
    "a database index",
    "connection pooling",
    "rate limiting",
    "a message queue",
    "the outbox pattern",
    "idempotency keys",
    "optimistic locking",
    "a write-ahead log",
    "consistent hashing",
    "a reverse proxy",
    "TLS termination",
    "a CDN",
    "database replication",
    "read replicas",
    "sharding",
    "a bloom filter",
    "an LRU cache",
    "cache invalidation",
    "eventual consistency",
    "the CAP theorem",
    "a saga",
    "two-phase commit",
    "event sourcing",
    "CQRS",
    "a service mesh",
    "blue-green deployment",
    "canary releases",
    "feature flags",
    "health checks",
    "graceful shutdown",
    "backpressure",
    "a dead letter queue",
    "exponential backoff",
    "distributed tracing",
    "structured logging",
    "a p99 latency target",
    "horizontal scaling",
    "vertical scaling",
    "a container image",
    "a Kubernetes pod",
    "a readiness probe",
    "an API gateway",
    "OAuth 2.0",
    "JSON Web Tokens",
    "password hashing",
    "SQL injection",
    "a database transaction",
    "isolation levels",
    "deadlocks",
    "a B-tree",
    "a time series database",
    "full-text search",
    "a vector index",
    "change data capture",
    "a cron job",
    "a job queue",
    "WebSockets",
    "server-sent events",
    "gRPC",
    "GraphQL",
    "HTTP/2",
    "keep-alive connections",
]


def prompts() -> list[str]:
    return [
        f"Explain {topic} to a new backend developer in about 250 words, with one example."
        for topic in TOPICS
    ]


@dataclass(frozen=True)
class Server:
    name: str
    base_url: str
    model: str
    headers: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    metrics_url: str | None = None
    peaks: tuple[str, ...] = ()

    def body(self, prompt: str, max_tokens: int) -> dict[str, Any]:
        return {
            **self.extra,
            "model": self.model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }


@dataclass(frozen=True)
class Request:
    sent: float
    first_token: float | None
    last_token: float | None
    finished: float
    chunks: int
    completion_tokens: int | None
    error: str | None
    chunk_times: tuple[float, ...] = ()

    def tokens_per_chunk(self) -> float:
        if self.completion_tokens and self.chunks:
            return self.completion_tokens / self.chunks
        return 1.0


@dataclass
class Trace:
    chunks: list[float] = field(default_factory=list)
    first_tokens: list[tuple[float, float]] = field(default_factory=list)
    sent: list[float] = field(default_factory=list)
    requests: list[Request] = field(default_factory=list)
    peaks: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Level:
    server: str
    users: int
    window_seconds: float
    requests: int
    errors: dict[str, int]
    tokens_per_second: float
    ttft_ms: Spread
    waiting_at_end: int
    request_seconds: float
    after_last_token_ms: float
    request_tokens_per_second: float
    completion_tokens: float
    chunks_per_request: float
    peaks: dict[str, float]
    window_start: float
    window_end: float


async def ask(
    client: httpx2.AsyncClient,
    server: Server,
    body: dict[str, Any],
    trace: Trace,
    clock: Clock,
) -> Request:
    sent = clock()
    trace.sent.append(sent)
    first: float | None = None
    last: float | None = None
    times: list[float] = []
    tokens: int | None = None
    error: str | None = None
    try:
        async with client.stream(
            "POST", f"{server.base_url}/chat/completions", json=body, headers=server.headers
        ) as response:
            if response.status_code != 200:
                await response.aread()
                error = f"HTTP {response.status_code}"
            else:
                async for line in response.aiter_lines():
                    if not line.startswith("data: {"):
                        continue
                    event = json.loads(line[6:])
                    if "error" in event:
                        error = "error event"
                    if event.get("usage"):
                        tokens = event["usage"].get("completion_tokens")
                    for choice in event.get("choices") or []:
                        if choice.get("delta", {}).get("content"):
                            now = clock()
                            if first is None:
                                first = now
                                trace.first_tokens.append((sent, now))
                            last = now
                            times.append(now)
                            trace.chunks.append(now)
    except httpx2.HTTPError as caught:
        error = type(caught).__name__
    return Request(sent, first, last, clock(), len(times), tokens, error, tuple(times))


async def user(
    client: httpx2.AsyncClient,
    server: Server,
    index: int,
    max_tokens: int,
    trace: Trace,
    clock: Clock,
) -> None:
    questions = prompts()
    turn = 0
    while True:
        prompt = questions[(index + turn * 7) % len(questions)]
        trace.requests.append(
            await ask(client, server, server.body(prompt, max_tokens), trace, clock)
        )
        turn += 1


def metric_values(text: str, names: Sequence[str]) -> dict[str, float]:
    values: dict[str, float] = {}
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name in names:
                values[sample.name] = values.get(sample.name, 0.0) + sample.value
    return values


async def watch(client: httpx2.AsyncClient, server: Server, trace: Trace) -> None:
    if server.metrics_url is None or not server.peaks:
        return
    while True:
        try:
            response = await client.get(server.metrics_url)
            if response.status_code == 200:
                for name, value in metric_values(response.text, server.peaks).items():
                    trace.peaks[name] = max(value, trace.peaks.get(name, value))
        except httpx2.HTTPError, ValueError:
            pass
        await asyncio.sleep(1)


async def run_level(
    client: httpx2.AsyncClient,
    server: Server,
    users: int,
    seconds: float,
    warmup: float,
    max_tokens: int,
    clock: Clock = time.monotonic,
    wall: Clock = time.time,
) -> Level:
    trace = Trace()
    start, start_wall = clock(), wall()
    tasks = [
        asyncio.create_task(user(client, server, index, max_tokens, trace, clock))
        for index in range(users)
    ]
    watcher = asyncio.create_task(watch(client, server, trace))
    await asyncio.sleep(warmup)
    trace.peaks.clear()
    await asyncio.sleep(seconds - warmup)
    end = clock()
    for task in [*tasks, watcher]:
        task.cancel()
    await asyncio.gather(*tasks, watcher, return_exceptions=True)
    level = summarize(server.name, users, start + warmup, end, trace)
    offset = start_wall - start
    return replace(
        level, window_start=level.window_start + offset, window_end=level.window_end + offset
    )


def summarize(server: str, users: int, begin: float, end: float, trace: Trace) -> Level:
    def inside(moment: float) -> bool:
        return begin <= moment < end

    window = end - begin
    done = [request for request in trace.requests if inside(request.finished)]
    good = [request for request in done if request.error is None]
    errors: dict[str, int] = {}
    for request in done:
        if request.error is not None:
            errors[request.error] = errors.get(request.error, 0) + 1
    firsts = [(sent, first) for sent, first in trace.first_tokens if inside(sent)]
    merged = sum(
        (request.tokens_per_chunk() - 1)
        * sum(1 for moment in request.chunk_times if inside(moment))
        for request in trace.requests
    )
    speeds = [
        request.tokens_per_chunk()
        * (request.chunks - 1)
        / (request.last_token - request.first_token)
        for request in good
        if request.first_token is not None
        and request.last_token is not None
        and request.last_token > request.first_token
    ]
    counted = [request.completion_tokens for request in good if request.completion_tokens]
    return Level(
        server=server,
        users=users,
        window_seconds=window,
        requests=len(done),
        errors=errors,
        tokens_per_second=(sum(1 for moment in trace.chunks if inside(moment)) + merged) / window,
        ttft_ms=Spread.of([1000 * (first - sent) for sent, first in firsts]),
        waiting_at_end=sum(1 for sent in trace.sent if inside(sent)) - len(firsts),
        request_seconds=percentile([request.finished - request.sent for request in good], 50),
        after_last_token_ms=percentile(
            [
                1000 * (request.finished - request.last_token)
                for request in good
                if request.last_token is not None
            ],
            50,
        ),
        request_tokens_per_second=percentile(speeds, 50),
        completion_tokens=sum(counted) / len(counted) if counted else 0.0,
        chunks_per_request=sum(request.chunks for request in good) / len(good) if good else 0.0,
        peaks=dict(trace.peaks),
        window_start=begin,
        window_end=end,
    )


COLUMNS = [
    "Users",
    "Requests",
    "Output tokens/s",
    "TTFT p50",
    "TTFT p95",
    "No first token yet",
    "Request time p50",
    "After last token p50",
    "Tokens/s per request (p50)",
    "Tokens per request",
    "Chunks per request",
    "Errors",
]


def number(value: float, spec: str, unit: str = "") -> str:
    return "-" if math.isnan(value) else f"{value:{spec}}{unit}"


def markdown(levels: Sequence[Level]) -> str:
    peaks = sorted({name for level in levels for name in level.peaks})
    header = [*COLUMNS, *(f"{name} (peak)" for name in peaks)]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for level in levels:
        cells = [
            str(level.users),
            str(level.requests),
            f"{level.tokens_per_second:,.0f}",
            number(level.ttft_ms.p50, ",.0f", " ms"),
            number(level.ttft_ms.p95, ",.0f", " ms"),
            str(level.waiting_at_end),
            number(level.request_seconds, ".1f", " s"),
            number(level.after_last_token_ms, ",.0f", " ms"),
            number(level.request_tokens_per_second, ".1f"),
            f"{level.completion_tokens:.0f}" if level.completion_tokens else "-",
            f"{level.chunks_per_request:.0f}" if level.chunks_per_request else "-",
            str(sum(level.errors.values())),
            *(f"{level.peaks[name]:g}" if name in level.peaks else "-" for name in peaks),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


async def measure(args: argparse.Namespace) -> list[Level]:
    headers = {"authorization": f"Bearer {args.api_key}"} if args.api_key else {}
    server = Server(
        name=args.name,
        base_url=args.base_url.removesuffix("/"),
        model=args.model,
        headers=headers,
        extra=json.loads(args.extra),
        metrics_url=args.metrics_url,
        peaks=tuple(args.peak),
    )
    limits = httpx2.Limits(max_connections=None, max_keepalive_connections=max(args.users))
    timeout = httpx2.Timeout(args.seconds * 2, connect=10)
    levels = []
    async with httpx2.AsyncClient(limits=limits, timeout=timeout) as client:
        for users in args.users:
            level = await run_level(
                client, server, users, args.seconds, args.warmup, args.max_tokens
            )
            levels.append(level)
            print(
                f"{server.name} {users} users: {level.tokens_per_second:,.0f} tokens/s, "
                f"TTFT p50 {level.ttft_ms.p50:,.0f} ms, errors {sum(level.errors.values())}",
                file=sys.stderr,
            )
            await asyncio.sleep(args.pause)
    return levels


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m loadtest.capacity",
        description="Keep N users streaming from one OpenAI-compatible server and measure it.",
    )
    parser.add_argument("--name", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--api-key", default=os.environ.get("LOADTEST_API_KEY", ""))
    parser.add_argument("--extra", default="{}", help="JSON object added to every request")
    parser.add_argument("--users", type=int, nargs="+", default=[1, 8, 32, 64])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--warmup", type=float, default=10)
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--pause", type=float, default=5)
    parser.add_argument("--metrics-url")
    parser.add_argument("--peak", action="append", default=[])
    parser.add_argument("--json")
    args = parser.parse_args(argv)
    if not 0 <= args.warmup < args.seconds:
        parser.error("--warmup must be shorter than --seconds")
    if sys.platform == "win32":
        levels = asyncio.run(measure(args))
    else:
        levels = uvloop.run(measure(args))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as file:
            json.dump([asdict(level) for level in levels], file, indent=2)
    print(markdown(levels))


if __name__ == "__main__":
    main()
