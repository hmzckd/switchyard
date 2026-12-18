import asyncio
import json
from pathlib import Path

import httpx2
import pytest

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from loadtest.capacity import (
    Request,
    Server,
    Trace,
    main,
    markdown,
    metric_values,
    prompts,
    run_level,
    summarize,
)
from tests.support.servers import running_server


def request(
    sent: float, first: float, last: float, chunks: int, tokens: int | None = None
) -> Request:
    return Request(sent, first, last, last, chunks, tokens, None)


def test_counts_only_the_tokens_inside_the_window() -> None:
    trace = Trace(chunks=[1.0, 9.0, 10.0, 11.0, 15.0, 19.9, 20.0, 25.0])

    level = summarize("server", 4, begin=10.0, end=20.0, trace=trace)

    assert level.tokens_per_second == 4 / 10
    assert level.window_seconds == 10.0


def test_ttft_includes_requests_that_have_not_finished_and_counts_those_still_waiting() -> None:
    trace = Trace(
        sent=[5.0, 12.0, 13.0, 18.0, 19.0],
        first_tokens=[(5.0, 11.0), (12.0, 12.5), (13.0, 14.0)],
        requests=[request(12.0, 12.5, 13.5, 11)],
    )

    level = summarize("server", 4, begin=10.0, end=20.0, trace=trace)

    assert level.ttft_ms.p50 == 500.0
    assert level.ttft_ms.p95 == 1000.0
    assert level.waiting_at_end == 2
    assert level.requests == 1


def test_speed_per_request_uses_the_time_between_the_first_and_last_token() -> None:
    trace = Trace(
        requests=[
            request(10.0, 10.5, 12.5, 41, tokens=41),
            request(11.0, 11.2, 12.2, 21, tokens=21),
            request(12.0, 12.1, 12.1, 1, tokens=1),
        ]
    )

    level = summarize("server", 2, begin=10.0, end=20.0, trace=trace)

    assert level.request_tokens_per_second == 20.0
    assert level.completion_tokens == 21.0
    assert level.chunks_per_request == 21.0


def test_counts_tokens_from_usage_when_one_chunk_carries_several() -> None:
    merged = Request(
        10.0, 10.5, 12.5, 12.6, 5, 20, None, chunk_times=(10.5, 11.0, 11.5, 12.0, 12.5)
    )
    started_before = Request(8.0, 9.5, 10.0, 10.1, 3, 6, None, chunk_times=(9.5, 9.75, 10.0))
    unfinished = 15.0
    trace = Trace(
        chunks=[*merged.chunk_times, *started_before.chunk_times, unfinished],
        requests=[started_before, merged],
    )

    level = summarize("server", 2, begin=10.0, end=20.0, trace=trace)

    assert level.tokens_per_second == pytest.approx((5 * 4 + 1 * 2 + 1) / 10)
    assert level.request_tokens_per_second == 4 * 4 / 2.0


def test_counts_the_requests_that_finished_inside_the_window() -> None:
    trace = Trace(
        requests=[
            request(1.0, 1.5, 9.0, 10),
            request(2.0, 3.0, 12.0, 10),
            request(11.0, 11.5, 19.0, 10),
        ]
    )

    level = summarize("server", 2, begin=10.0, end=20.0, trace=trace)

    assert level.requests == 2


def test_reports_the_request_time_and_the_wait_after_the_last_token() -> None:
    trace = Trace(
        requests=[
            Request(10.0, 10.5, 14.5, 20.5, 81, 81, None),
            Request(11.0, 11.2, 13.2, 13.2, 41, 41, None),
            Request(12.0, 12.1, 16.1, 17.1, 81, 81, None),
        ]
    )

    level = summarize("server", 3, begin=10.0, end=30.0, trace=trace)

    assert level.request_seconds == pytest.approx(5.1)
    assert level.after_last_token_ms == 1000.0
    assert level.chunks_per_request == pytest.approx(203 / 3)


def test_shows_a_dash_when_no_request_finished() -> None:
    level = summarize("server", 64, begin=10.0, end=20.0, trace=Trace(chunks=[11.0, 12.0]))

    row = markdown([level]).splitlines()[-1]

    assert "nan" not in row
    assert "| - |" in row


def test_errors_are_counted_by_kind() -> None:
    failed = Request(11.0, None, None, 11.1, 0, None, "HTTP 503")
    trace = Trace(requests=[failed, failed, request(12.0, 12.1, 13.0, 10)])

    level = summarize("server", 2, begin=10.0, end=20.0, trace=trace)

    assert level.errors == {"HTTP 503": 2}
    assert level.requests == 3


def test_reads_peak_metrics_summed_over_labels() -> None:
    text = "\n".join(
        [
            "# TYPE vllm:num_requests_running gauge",
            'vllm:num_requests_running{engine="0"} 30.0',
            'vllm:num_requests_running{engine="1"} 4.0',
            "# TYPE other gauge",
            "other 7.0",
        ]
    )

    assert metric_values(text, ["vllm:num_requests_running"]) == {"vllm:num_requests_running": 34.0}


def test_every_user_starts_with_a_different_question() -> None:
    questions = prompts()

    assert len(set(questions)) == len(questions) == 64


async def test_keeps_the_users_busy_and_measures_the_server() -> None:
    settings = FakeSettings(
        _env_file=None, api_key="k", first_token_delay_ms=100, tokens_per_second=50
    )
    async with running_server(create_fake_app(settings)) as url, httpx2.AsyncClient() as client:
        server = Server("fake", f"{url}/v1", "sim-large", headers={"authorization": "Bearer k"})
        level = await run_level(client, server, users=4, seconds=1.6, warmup=0.4, max_tokens=10)

    assert level.errors == {}
    assert 10 <= level.requests <= 16
    assert 110 <= level.tokens_per_second <= 170
    assert 90 <= level.ttft_ms.p50 <= 300
    assert 40 <= level.request_tokens_per_second <= 60
    assert level.completion_tokens == level.chunks_per_request == 10
    assert level.window_end - level.window_start == pytest.approx(1.2, abs=0.1)
    assert "| 4 |" in markdown([level])


async def test_writes_the_levels_as_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = FakeSettings(_env_file=None, first_token_delay_ms=10, tokens_per_second=200)
    async with running_server(create_fake_app(settings)) as url:
        out = tmp_path / "levels.json"
        argv = [
            "--name",
            "fake",
            "--base-url",
            f"{url}/v1",
            "--model",
            "sim-large",
            "--users",
            "1",
            "2",
            "--seconds",
            "0.6",
            "--warmup",
            "0.1",
            "--max-tokens",
            "5",
            "--pause",
            "0",
            "--json",
            str(out),
        ]
        await asyncio.to_thread(main, argv)

    levels = json.loads(out.read_text())
    assert [level["users"] for level in levels] == [1, 2]
    assert levels[0]["ttft_ms"]["p50"] > 0
    assert "| Users |" in capsys.readouterr().out
