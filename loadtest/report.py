from collections.abc import Sequence
from dataclasses import dataclass

from loadtest.run import Summary

TARGETS = [
    "Streams",
    "Target",
    "Requests",
    "Errors",
    "In flight",
    "TTFT p50",
    "TTFT p95",
    "TTFT p99",
]
GATEWAY = [
    "Streams",
    "Added TTFT p50",
    "Added TTFT p95",
    "Added TTFT p99",
    "Gateway memory (peak)",
    "Gateway CPU",
    "Open streams (peak)",
    "Latest start",
]


@dataclass(frozen=True)
class Settings:
    seconds: float
    max_tokens: int
    first_token_ms: float
    tokens_per_second: float

    def describe(self, stream_seconds: float) -> str:
        length = f"{stream_seconds:.1f} s"
        return " ".join(
            [
                f"Each stream asks for {self.max_tokens} tokens. The fake provider sends the first",
                f"one after {self.first_token_ms:.0f} ms, then {self.tokens_per_second:g} tokens",
                f"per second, so one stream takes {length}. Requests start at a fixed rate",
                f"(streams / {length}) for {self.seconds:g} s, whether earlier ones have answered",
                f"or not (open loop). Only requests due after the first {length} count.",
                "Times are measured from when a request was due to start.",
            ]
        )


def row(cells: Sequence[object]) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def header(names: Sequence[str]) -> list[str]:
    return [row(names), row(["---"] * len(names))]


def errors(summary: Summary) -> str:
    total = sum(summary.errors.values())
    if total == 0:
        return "0"
    kinds = ", ".join(f"{kind}: {count}" for kind, count in sorted(summary.errors.items()))
    return f"{total} ({kinds})"


def ms(value: float, sign: str = "") -> str:
    return f"{value:{sign}.0f} ms"


def optional(value: float | None, unit: str) -> str:
    return "-" if value is None else f"{value:.0f}{unit}"


def markdown(settings: Settings, stream_seconds: float, summaries: Sequence[Summary]) -> str:
    lines = [settings.describe(stream_seconds), "", *header(TARGETS)]
    for summary in summaries:
        spread = summary.ttft_ms
        lines.append(
            row(
                [
                    summary.concurrency,
                    summary.target,
                    summary.requests,
                    errors(summary),
                    f"{summary.in_flight:.0f}",
                    ms(spread.p50),
                    ms(spread.p95),
                    ms(spread.p99),
                ]
            )
        )
    lines += ["", *header(GATEWAY)]
    pairs: dict[int, dict[str, Summary]] = {}
    for summary in summaries:
        pairs.setdefault(summary.concurrency, {})[summary.target] = summary
    for concurrency, pair in pairs.items():
        if {"direct", "gateway"} - pair.keys():
            continue
        direct, gateway = pair["direct"].ttft_ms, pair["gateway"]
        added = gateway.ttft_ms
        lines.append(
            row(
                [
                    concurrency,
                    ms(added.p50 - direct.p50, "+"),
                    ms(added.p95 - direct.p95, "+"),
                    ms(added.p99 - direct.p99, "+"),
                    optional(gateway.peak_memory_mb, " MB"),
                    optional(gateway.cpu_percent, " %"),
                    optional(gateway.peak_open_streams, ""),
                    ms(max(gateway.late_start_ms, pair["direct"].late_start_ms)),
                ]
            )
        )
    return "\n".join(lines)
