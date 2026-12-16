import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

from switchyard.usage.recorder import RejectedEntries, UsageRecorder
from tests.support.polling import eventually
from tests.support.usage import MemorySink, usage_entry


@asynccontextmanager
async def running(sink: MemorySink, **settings: Any) -> AsyncIterator[UsageRecorder]:
    recorder = UsageRecorder(sink, **{"retry_seconds": 0.01, **settings})
    recorder.start()
    try:
        yield recorder
    finally:
        await recorder.close()


def has(sink: MemorySink, count: int) -> Callable[[], Any]:
    async def check() -> bool:
        return len(sink.entries) == count

    return check


async def test_a_full_batch_is_written_without_waiting_for_the_timer() -> None:
    sink = MemorySink()
    async with running(sink, batch_size=100, flush_seconds=60) as recorder:
        for _ in range(250):
            await recorder.record(usage_entry())

        await eventually(has(sink, 200))
        assert [len(batch) for batch in sink.batches] == [100, 100]


async def test_a_small_batch_is_written_when_the_timer_runs_out() -> None:
    sink = MemorySink()
    async with running(sink, batch_size=100, flush_seconds=0.05) as recorder:
        for _ in range(3):
            await recorder.record(usage_entry())

        await eventually(has(sink, 3), within_seconds=1)
        assert [len(batch) for batch in sink.batches] == [3]


async def test_closing_writes_everything_still_in_the_queue() -> None:
    sink = MemorySink()
    entries = [usage_entry() for _ in range(5)]
    async with running(sink, flush_seconds=60) as recorder:
        for entry in entries:
            await recorder.record(entry)

    assert sink.entries == entries


async def test_a_failed_write_is_retried_with_the_same_records() -> None:
    sink = MemorySink(failures=2)
    entry = usage_entry()
    async with running(sink, flush_seconds=0.01) as recorder:
        await recorder.record(entry)

        await eventually(has(sink, 1))

    assert sink.calls == 3
    assert sink.entries == [entry]


async def test_a_full_queue_makes_the_request_wait() -> None:
    sink = MemorySink()
    sink.gate.clear()
    async with running(sink, queue_size=2, batch_size=1, flush_seconds=0.01) as recorder:
        for _ in range(3):
            await recorder.record(usage_entry())
        waiting = asyncio.create_task(recorder.record(usage_entry()))
        await asyncio.sleep(0.05)
        assert not waiting.done()

        sink.gate.set()
        await asyncio.wait_for(waiting, 1)
        await eventually(has(sink, 4))


async def test_a_request_cancelled_while_waiting_still_gets_its_record() -> None:
    sink = MemorySink()
    sink.gate.clear()
    cancelled_entry = usage_entry(status="cancelled")
    async with running(sink, queue_size=2, batch_size=1, flush_seconds=0.01) as recorder:
        for _ in range(3):
            await recorder.record(usage_entry())
        waiting = asyncio.create_task(recorder.record(cancelled_entry))
        await asyncio.sleep(0.05)

        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        sink.gate.set()

        await eventually(has(sink, 4))
    assert cancelled_entry in sink.entries


async def test_closing_gives_up_after_its_deadline_and_says_how_many_are_lost(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sink = MemorySink(failures=1_000)
    recorder = UsageRecorder(sink, flush_seconds=0.01, retry_seconds=0.01, shutdown_seconds=0.1)
    recorder.start()
    for _ in range(3):
        await recorder.record(usage_entry())

    with caplog.at_level(logging.ERROR, logger="switchyard.usage"):
        await recorder.close()

    assert sink.entries == []
    assert "were not written before shutdown" in caplog.text


async def test_a_batch_the_database_refuses_is_logged_and_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    sink = MemorySink(failures=1, error=RejectedEntries("violates foreign key constraint"))
    refused = usage_entry(request_id="req-refused")
    accepted = usage_entry()
    with caplog.at_level(logging.ERROR, logger="switchyard.usage"):
        async with running(sink, flush_seconds=0.01) as recorder:
            await recorder.record(refused)
            await eventually(called(sink))
            await recorder.record(accepted)
            await eventually(has(sink, 1))

    assert sink.entries == [accepted]
    assert "req-refused" in caplog.text
    assert "violates foreign key constraint" in caplog.text


def called(sink: MemorySink) -> Callable[[], Any]:
    async def check() -> bool:
        return sink.calls >= 1

    return check
