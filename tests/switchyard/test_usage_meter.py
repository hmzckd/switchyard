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


async def finish_stream(
    sink: MemorySink, alias: str, outcome: StreamOutcome, answered_by: int = 0
) -> None:
    providers: dict[str, Any] = {"fake": object()}
    router = Router(fake_catalog(), providers, StreamTimeouts(30, 15, 300))
    recorder = UsageRecorder(sink, flush_seconds=60)
    recorder.start()
    route = router.route(alias, "chat", EVERY_ALIAS)
    meter = Meter(recorder, route, KEY_ID, "req-1", 30)
    meter.use(route.candidates[answered_by])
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
    assert not entry.fallback_used


async def test_an_answer_from_a_backup_target_is_charged_at_its_price(sink: MemorySink) -> None:
    usage = Usage(prompt_tokens=7, completion_tokens=3, total_tokens=10)
    outcome = StreamOutcome(status="completed", ttft_seconds=0.1, usage=usage)

    await finish_stream(sink, "chat-smart", outcome, answered_by=1)

    [entry] = sink.entries
    assert (entry.provider, entry.model) == ("fake", "sim-large")
    assert entry.fallback_used
    assert entry.cost_micro_usd == 7 * 1 + 3 * 5
