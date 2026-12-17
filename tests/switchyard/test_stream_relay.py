import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from switchyard.providers.base import Chunk
from switchyard.providers.errors import UpstreamStreamError, UpstreamTimeoutError
from switchyard.streaming import StreamOutcome, StreamRelay, StreamTimeouts, is_visible

TIMEOUTS = StreamTimeouts(first_token=1.0, idle=1.0, total=5.0)


def role_chunk() -> Chunk:
    return {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}


def content_chunk(text: str) -> Chunk:
    return {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}


def finish_chunk() -> Chunk:
    return {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}


def usage_chunk() -> Chunk:
    return {
        "choices": [],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }


class Upstream:
    def __init__(self, chunks: list[Chunk], delay: float = 0.0, fail: Exception | None = None):
        self.chunks = chunks
        self.delay = delay
        self.fail = fail
        self.closed = False
        self.sent = 0

    async def stream(self) -> AsyncGenerator[Chunk]:
        try:
            for chunk in self.chunks:
                await asyncio.sleep(self.delay)
                self.sent += 1
                yield chunk
            if self.fail is not None:
                raise self.fail
        finally:
            self.closed = True


def relay_for(upstream: Upstream, wants_usage: bool = False, **timeouts: float) -> StreamRelay:
    limits = StreamTimeouts(**{**TIMEOUTS.__dict__, **timeouts})
    return StreamRelay("p", upstream.stream(), limits, wants_usage, "req-1", "a", "p/m")


async def collect(relay: StreamRelay) -> list[str]:
    return [event async for event in relay.events()]


def payloads(events: list[str]) -> list[Any]:
    data = [event.removeprefix("data: ").strip() for event in events]
    return [item if item == "[DONE]" else json.loads(item) for item in data]


@pytest.mark.parametrize(
    ("chunk", "visible"),
    [
        (role_chunk(), False),
        (content_chunk("hi"), True),
        (content_chunk(""), False),
        (finish_chunk(), True),
        (usage_chunk(), False),
        ({"choices": [{"delta": {"tool_calls": [{"index": 0}]}}]}, True),
    ],
)
def test_knows_which_chunks_the_user_can_see(chunk: Chunk, visible: bool) -> None:
    assert is_visible(chunk) is visible


async def test_open_waits_for_the_first_visible_token() -> None:
    upstream = Upstream([role_chunk(), content_chunk("hi"), finish_chunk()], delay=0.05)
    relay = relay_for(upstream)

    await relay.open()

    assert upstream.sent == 2
    assert relay.outcome.ttft_seconds is not None and relay.outcome.ttft_seconds >= 0.1


async def test_relays_every_chunk_then_done_and_hides_usage_unless_asked() -> None:
    chunks = [role_chunk(), content_chunk("hi"), finish_chunk(), usage_chunk()]
    relay = relay_for(Upstream(chunks))

    await relay.open()
    events = payloads(await collect(relay))

    assert events == [role_chunk(), content_chunk("hi"), finish_chunk(), "[DONE]"]
    assert relay.outcome.status == "completed"
    assert relay.outcome.usage is not None and relay.outcome.usage.total_tokens == 5


async def test_passes_usage_through_when_the_client_asked() -> None:
    chunks = [content_chunk("hi"), finish_chunk(), usage_chunk()]
    relay = relay_for(Upstream(chunks), wants_usage=True)

    await relay.open()
    events = payloads(await collect(relay))

    assert events[-2] == usage_chunk()


async def test_no_first_token_in_time_fails_before_anything_is_sent() -> None:
    upstream = Upstream([role_chunk(), content_chunk("late")], delay=0.3)
    relay = relay_for(upstream, first_token=0.2)

    with pytest.raises(UpstreamTimeoutError):
        await relay.open()

    assert upstream.closed


async def test_a_silent_stream_ends_with_a_timeout_error_event() -> None:
    chunks = [content_chunk("a"), content_chunk("b")]
    upstream = Upstream(chunks)
    relay = relay_for(upstream, idle=0.2)
    await relay.open()
    upstream.delay = 0.5

    events = payloads(await collect(relay))

    assert events[0] == content_chunk("a")
    assert events[1]["error"]["code"] == "upstream_timeout"
    assert events[2] == "[DONE]"
    assert relay.outcome.status == "failed"


async def test_a_broken_stream_ends_with_an_error_event() -> None:
    upstream = Upstream([content_chunk("a")], fail=UpstreamStreamError("p", "connection broke"))
    relay = relay_for(upstream)
    await relay.open()

    events = payloads(await collect(relay))

    assert events[1]["error"]["code"] == "upstream_error"
    assert relay.outcome.error_code == "upstream_error"


async def test_closing_the_relay_closes_the_upstream() -> None:
    upstream = Upstream([content_chunk(str(n)) for n in range(100)])
    relay = relay_for(upstream)
    await relay.open()
    events = relay.events()
    await anext(events)
    await anext(events)

    await events.aclose()

    assert upstream.closed
    assert upstream.sent < 100
    assert relay.outcome.status == "cancelled"


async def test_cancelling_the_relay_while_it_waits_closes_the_upstream() -> None:
    upstream = Upstream([content_chunk(str(n)) for n in range(100)], delay=0.01)
    relay = relay_for(upstream)
    await relay.open()

    async def consume() -> None:
        async for _ in relay.events():
            pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert upstream.closed
    assert relay.outcome.status == "cancelled"


class Finished:
    def __init__(self) -> None:
        self.outcomes: list[StreamOutcome] = []

    async def __call__(self, outcome: StreamOutcome) -> None:
        self.outcomes.append(outcome)


def reporting_relay(upstream: Upstream, finished: Finished, **timeouts: float) -> StreamRelay:
    limits = StreamTimeouts(**{**TIMEOUTS.__dict__, **timeouts})
    return StreamRelay(
        "p", upstream.stream(), limits, False, "req-1", "a", "p/m", on_finish=finished
    )


async def test_a_finished_stream_is_reported_once_with_its_usage() -> None:
    finished = Finished()
    relay = reporting_relay(
        Upstream([role_chunk(), content_chunk("hello"), finish_chunk(), usage_chunk()]), finished
    )
    await relay.open()
    await collect(relay)
    await relay.close()
    await relay.finish()

    assert len(finished.outcomes) == 1
    outcome = finished.outcomes[0]
    assert outcome.status == "completed"
    assert outcome.usage is not None and outcome.usage.completion_tokens == 2
    assert outcome.output_characters == len("hello")


async def test_a_cancelled_stream_reports_how_much_text_was_sent() -> None:
    finished = Finished()
    relay = reporting_relay(Upstream([content_chunk("abc") for _ in range(100)]), finished)
    await relay.open()
    events = relay.events()
    await anext(events)
    await anext(events)

    await events.aclose()

    assert [outcome.status for outcome in finished.outcomes] == ["cancelled"]
    assert finished.outcomes[0].usage is None
    assert finished.outcomes[0].output_characters >= 6


async def test_a_stream_that_fails_before_the_first_token_leaves_the_report_to_the_caller() -> None:
    finished = Finished()
    upstream = Upstream([role_chunk()], delay=0.2)
    relay = reporting_relay(upstream, finished, first_token=0.05)

    with pytest.raises(UpstreamTimeoutError):
        await relay.open()

    assert upstream.closed
    assert finished.outcomes == []


def test_time_spent_on_a_failed_target_comes_off_the_total() -> None:
    assert TIMEOUTS.after(2.0) == StreamTimeouts(first_token=1.0, idle=1.0, total=3.0)
