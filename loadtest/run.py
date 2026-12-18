import asyncio
import json
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2
from prometheus_client.parser import text_string_to_metric_families

from loadtest.stats import Spread, in_flight

PROMPT = "Write a short note about the night train."
Clock = Callable[[], float]


@dataclass(frozen=True)
class Target:
    name: str
    base_url: str
    model: str
    headers: dict[str, str] = field(default_factory=dict)
    metrics_url: str | None = None


@dataclass(frozen=True)
class Load:
    concurrency: int
    seconds: float
    stream_seconds: float
    max_tokens: int

    @property
    def rate(self) -> float:
        return self.concurrency / self.stream_seconds

    @property
    def requests(self) -> int:
        return round(self.rate * self.seconds)

    def body(self, model: str) -> dict[str, Any]:
        return {
            "model": model,
            "stream": True,
            "max_tokens": self.max_tokens,
            "messages": [{"role": "user", "content": PROMPT}],
        }


@dataclass(frozen=True)
class Outcome:
    scheduled: float
    sent: float
    first_token: float | None
    finished: float
    error: str | None


@dataclass(frozen=True)
class Sample:
    at: float
    resident_bytes: float
    cpu_seconds: float
    open_streams: float


@dataclass(frozen=True)
class Summary:
    target: str
    concurrency: int
    requests: int
    errors: dict[str, int]
    in_flight: float
    ttft_ms: Spread
    duration_s: Spread
    late_start_ms: float
    peak_memory_mb: float | None
    cpu_percent: float | None
    peak_open_streams: float | None


def has_content(line: str) -> bool:
    if not line.startswith("data: {"):
        return False
    choices = json.loads(line[6:]).get("choices") or []
    return any(choice.get("delta", {}).get("content") for choice in choices)


async def stream_once(
    client: httpx2.AsyncClient,
    target: Target,
    body: dict[str, Any],
    scheduled: float,
    clock: Clock = time.monotonic,
) -> Outcome:
    sent = clock()
    first_token: float | None = None
    error: str | None = None
    try:
        async with client.stream(
            "POST", f"{target.base_url}/chat/completions", json=body, headers=target.headers
        ) as response:
            if response.status_code != 200:
                await response.aread()
                error = f"HTTP {response.status_code}"
            else:
                done = False
                async for line in response.aiter_lines():
                    if line.startswith('data: {"error"'):
                        error = "error event"
                    elif first_token is None and has_content(line):
                        first_token = clock()
                    elif line == "data: [DONE]":
                        done = True
                if error is None and not done:
                    error = "no [DONE]"
    except httpx2.HTTPError as caught:
        error = type(caught).__name__
    return Outcome(scheduled, sent, first_token, clock(), error)


def read_sample(text: str, at: float) -> Sample:
    values: dict[str, float] = {"open": 0.0, "rss": 0.0, "cpu": 0.0}
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == "switchyard_open_streams":
                values["open"] += sample.value
            elif sample.name == "process_resident_memory_bytes":
                values["rss"] = sample.value
            elif sample.name == "process_cpu_seconds_total":
                values["cpu"] = sample.value
    return Sample(at, values["rss"], values["cpu"], values["open"])


async def watch(
    client: httpx2.AsyncClient, url: str, start: float, samples: list[Sample], clock: Clock
) -> None:
    while True:
        try:
            response = await client.get(url)
            samples.append(read_sample(response.text, clock() - start))
        except httpx2.HTTPError:
            pass
        await asyncio.sleep(1)


async def run_load(
    client: httpx2.AsyncClient, target: Target, load: Load, clock: Clock = time.monotonic
) -> tuple[list[Outcome], list[Sample]]:
    body = load.body(target.model)
    samples: list[Sample] = []
    start = clock()
    watcher = None
    if target.metrics_url is not None:
        watcher = asyncio.create_task(watch(client, target.metrics_url, start, samples, clock))
    tasks = []
    for index in range(load.requests):
        scheduled = start + index / load.rate
        delay = scheduled - clock()
        if delay > 0:
            await asyncio.sleep(delay)
        tasks.append(asyncio.create_task(stream_once(client, target, body, scheduled, clock)))
    outcomes = await asyncio.gather(*tasks)
    if watcher is not None:
        watcher.cancel()
    return [shifted(outcome, start) for outcome in outcomes], samples


def shifted(outcome: Outcome, start: float) -> Outcome:
    return Outcome(
        outcome.scheduled - start,
        outcome.sent - start,
        None if outcome.first_token is None else outcome.first_token - start,
        outcome.finished - start,
        outcome.error,
    )


def summarize(
    target: Target, load: Load, outcomes: list[Outcome], samples: list[Sample]
) -> Summary:
    begin, end = load.stream_seconds, load.seconds
    steady = [outcome for outcome in outcomes if begin <= outcome.scheduled < end]
    good = [outcome for outcome in steady if outcome.error is None]
    errors: dict[str, int] = {}
    for outcome in steady:
        if outcome.error is not None:
            errors[outcome.error] = errors.get(outcome.error, 0) + 1
    window = [sample for sample in samples if begin <= sample.at <= end]
    cpu = None
    if len(window) >= 2:
        used = window[-1].cpu_seconds - window[0].cpu_seconds
        cpu = 100 * used / (window[-1].at - window[0].at)
    return Summary(
        target=target.name,
        concurrency=load.concurrency,
        requests=len(steady),
        errors=errors,
        in_flight=in_flight([(o.sent, o.finished) for o in outcomes], begin, end),
        ttft_ms=Spread.of(
            [1000 * (o.first_token - o.scheduled) for o in good if o.first_token is not None]
        ),
        duration_s=Spread.of([o.finished - o.scheduled for o in good]),
        late_start_ms=max((1000 * (o.sent - o.scheduled) for o in steady), default=0.0),
        peak_memory_mb=max((s.resident_bytes / 1e6 for s in window), default=None),
        cpu_percent=cpu,
        peak_open_streams=max((s.open_streams for s in window), default=None),
    )


async def calibrate(client: httpx2.AsyncClient, target: Target, max_tokens: int) -> float:
    load = Load(concurrency=1, seconds=1, stream_seconds=1, max_tokens=max_tokens)
    durations = []
    for _ in range(3):
        outcome = await stream_once(client, target, load.body(target.model), time.monotonic())
        if outcome.error is not None:
            raise RuntimeError(f"calibration request failed: {outcome.error}")
        durations.append(outcome.finished - outcome.sent)
    return statistics.median(durations)
