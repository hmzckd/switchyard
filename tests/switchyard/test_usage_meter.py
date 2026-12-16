import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest

from switchyard.openai.schemas import Usage
from switchyard.routing.router import Router
from switchyard.streaming import StreamOutcome, StreamTimeouts
from switchyard.usage.meter import Meter
from switchyard.usage.recorder import UsageRecorder
from tests.support.catalog import fake_catalog
from tests.support.keys import EVERY_ALIAS
from tests.support.usage import MemorySink

KEY_ID = uuid.uuid7()


@pytest.fixture
async def sink() -> AsyncIterator[MemorySink]:
    yield MemorySink()


async def finish_stream(sink: MemorySink, alias: str, outcome: StreamOutcome) -> None:
    providers: dict[str, Any] = {"fake": object()}
    router = Router(fake_catalog(), providers, StreamTimeouts(30, 15, 300))
    recorder = UsageRecorder(sink, flush_seconds=60)
    recorder.start()
    meter = Meter(recorder, router.route(alias, "chat", EVERY_ALIAS), KEY_ID, "req-1", 30)
    await meter.stream_finished(outcome)
    await recorder.close()


async def test_a_cancelled_stream_is_charged_for_the_text_already_sent(sink: MemorySink) -> None:
    outcome = StreamOutcome(status="cancelled", ttft_seconds=0.25, output_characters=61)

    await finish_stream(sink, "cloud-sim", outcome)

    [entry] = sink.entries
    assert entry.status == "cancelled"
    assert (entry.prompt_tokens, entry.completion_tokens) == (10, 21)
    assert entry.tokens_estimated
    assert entry.cost_micro_usd == 10 * 1 + 21 * 5
    assert entry.ttft_ms == 250
    assert entry.key_id == KEY_ID


async def test_a_stream_that_failed_before_any_text_costs_nothing(sink: MemorySink) -> None:
    await finish_stream(sink, "cloud-sim", StreamOutcome(status="failed"))

    [entry] = sink.entries
    assert entry.status == "error"
    assert (entry.prompt_tokens, entry.completion_tokens, entry.cost_micro_usd) == (0, 0, 0)
    assert entry.ttft_ms is None


async def test_a_completed_stream_uses_the_reported_usage(sink: MemorySink) -> None:
    usage = Usage(prompt_tokens=7, completion_tokens=3, total_tokens=10)
    outcome = StreamOutcome(status="completed", ttft_seconds=0.1, usage=usage, output_characters=99)

    await finish_stream(sink, "chat-smart", outcome)

    [entry] = sink.entries
    assert entry.status == "ok"
    assert (entry.prompt_tokens, entry.completion_tokens) == (7, 3)
    assert not entry.tokens_estimated
    assert entry.model == "sim-small"
