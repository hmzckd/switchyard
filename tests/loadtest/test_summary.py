import math

from loadtest.report import Settings, markdown
from loadtest.run import Load, Outcome, Sample, Target, has_content, read_sample, summarize
from loadtest.stats import Spread

LOAD = Load(concurrency=10, seconds=10, stream_seconds=2, max_tokens=20)
GATEWAY = Target("gateway", "http://gateway/v1", "cloud-sim")
DIRECT = Target("direct", "http://fake/v1", "sim-large")


def outcome(
    scheduled: float, ttft: float | None = 0.5, sent_late: float = 0.0, error: str | None = None
) -> Outcome:
    sent = scheduled + sent_late
    first = None if ttft is None else scheduled + ttft
    return Outcome(scheduled, sent, first, scheduled + 2.0, error)


def test_the_rate_keeps_the_asked_number_of_streams_open() -> None:
    assert LOAD.rate == 5.0
    assert LOAD.requests == 50


def test_only_lines_with_text_count_as_the_first_token() -> None:
    assert not has_content('data: {"choices":[{"delta":{"role":"assistant"}}]}')
    assert not has_content('data: {"choices":[{"delta":{"content":""}}]}')
    assert has_content('data: {"choices":[{"delta":{"content":"Hi"}}]}')
    assert not has_content("data: [DONE]")
    assert not has_content(": keep-alive")


def test_requests_due_during_the_warm_up_do_not_count() -> None:
    outcomes = [outcome(0.5, ttft=9.0), outcome(2.0), outcome(9.9), outcome(10.0, ttft=9.0)]

    summary = summarize(GATEWAY, LOAD, outcomes, [])

    assert summary.requests == 2
    assert summary.ttft_ms == Spread(500.0, 500.0, 500.0)


def test_waiting_to_be_sent_counts_as_latency() -> None:
    summary = summarize(GATEWAY, LOAD, [outcome(3.0, ttft=1.5, sent_late=1.0)], [])

    assert summary.ttft_ms.p50 == 1500.0
    assert summary.late_start_ms == 1000.0


def test_failed_requests_are_counted_by_kind_and_left_out_of_latency() -> None:
    outcomes = [
        outcome(3.0),
        outcome(4.0, ttft=None, error="HTTP 429"),
        outcome(5.0, ttft=None, error="HTTP 429"),
        outcome(6.0, ttft=None, error="ReadTimeout"),
    ]

    summary = summarize(GATEWAY, LOAD, outcomes, [])

    assert summary.requests == 4
    assert summary.errors == {"HTTP 429": 2, "ReadTimeout": 1}
    assert summary.ttft_ms == Spread(500.0, 500.0, 500.0)


def test_cpu_and_memory_come_from_the_samples_inside_the_window() -> None:
    samples = [
        Sample(at=1.0, resident_bytes=900e6, cpu_seconds=0.0, open_streams=0),
        Sample(at=2.0, resident_bytes=100e6, cpu_seconds=1.0, open_streams=4),
        Sample(at=6.0, resident_bytes=150e6, cpu_seconds=3.0, open_streams=9),
    ]

    summary = summarize(GATEWAY, LOAD, [outcome(3.0)], samples)

    assert summary.cpu_percent == 50.0
    assert summary.peak_memory_mb == 150.0
    assert summary.peak_open_streams == 9


def test_a_target_without_metrics_has_no_cpu_or_memory() -> None:
    summary = summarize(DIRECT, LOAD, [outcome(3.0)], [])

    assert summary.cpu_percent is None
    assert summary.peak_memory_mb is None


def test_reads_open_streams_of_every_alias_and_the_process_numbers() -> None:
    text = "\n".join(
        [
            'switchyard_open_streams{alias="chat-fast"} 3.0',
            'switchyard_open_streams{alias="cloud-sim"} 4.0',
            "process_resident_memory_bytes 1.5e+08",
            "process_cpu_seconds_total 12.5",
            "",
        ]
    )

    assert read_sample(text, at=4.0) == Sample(4.0, 1.5e8, 12.5, 7.0)


def test_the_report_shows_what_the_gateway_adds_on_top_of_the_direct_call() -> None:
    settings = Settings(seconds=10, max_tokens=20, first_token_ms=500, tokens_per_second=10)
    direct = summarize(DIRECT, LOAD, [outcome(3.0, ttft=0.5)], [])
    gateway = summarize(GATEWAY, LOAD, [outcome(3.0, ttft=0.52)], [])

    report = markdown(settings, 2.0, [direct, gateway])

    assert "| 10 | direct | 1 | 0 | 0 | 500 ms | 500 ms | 500 ms |" in report
    assert "| 10 | +20 ms | +20 ms | +20 ms | - | - | - | 0 ms |" in report
    assert not math.isnan(gateway.ttft_ms.p50)
