from collections.abc import AsyncIterator

from switchyard.openai.sse import sse_data


async def lines(*items: str) -> AsyncIterator[str]:
    for item in items:
        yield item


async def collect(*items: str) -> list[str]:
    return [data async for data in sse_data(lines(*items))]


async def test_reads_one_event_per_blank_line() -> None:
    assert await collect("data: {}", "", "data: [DONE]", "") == ["{}", "[DONE]"]


async def test_ignores_comments_and_other_fields() -> None:
    events = await collect(": keep-alive", "", "event: message", "id: 7", "data: x", "")

    assert events == ["x"]


async def test_joins_multi_line_data_and_accepts_no_space() -> None:
    assert await collect("data:a", "data: b", "") == ["a\nb"]


async def test_keeps_an_event_without_a_final_blank_line() -> None:
    assert await collect("data: last") == ["last"]
