from typing import Any

from switchyard.cache.answers import CachedAnswer
from switchyard.cache.replay import AnswerCollector, replay, replay_chunks
from tests.support.sse import DONE, json_events, parse_events

USAGE = {"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7}
COMPLETION: dict[str, Any] = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "created": 1766000000,
    "model": "sim-large",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "platform  four\nnow"},
            "finish_reason": "length",
        }
    ],
    "usage": USAGE,
}


def chunk(delta: dict[str, Any], finish_reason: str | None = None, index: int = 0) -> Any:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk",
        "created": 1766000000,
        "model": "sim-large",
        "choices": [{"index": index, "delta": delta, "finish_reason": finish_reason}],
    }


def collect(chunks: list[Any]) -> dict[str, Any] | None:
    collector = AnswerCollector()
    for item in chunks:
        collector.add(item)
    return collector.completion()


def test_a_stream_is_collected_into_one_completion() -> None:
    completion = collect(
        [
            chunk({"role": "assistant", "content": ""}),
            chunk({"content": "platform "}),
            chunk({"content": "four"}),
            chunk({}, "stop"),
            {**chunk({}), "choices": [], "usage": USAGE},
        ]
    )

    assert completion == {
        "id": "chatcmpl-1",
        "created": 1766000000,
        "model": "sim-large",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "platform four"},
                "finish_reason": "stop",
            }
        ],
        "usage": USAGE,
    }


def test_reasoning_text_is_kept_next_to_the_content() -> None:
    completion = collect(
        [
            chunk({"reasoning_content": "the board says "}),
            chunk({"reasoning_content": "four"}),
            chunk({"content": "platform four"}, "stop"),
        ]
    )

    assert completion is not None
    message = completion["choices"][0]["message"]
    assert message["reasoning_content"] == "the board says four"
    assert message["content"] == "platform four"


def test_choices_are_collected_by_index() -> None:
    completion = collect(
        [chunk({"content": "b"}, index=1), chunk({"content": "a"}, index=0), chunk({}, "stop")]
    )

    assert completion is not None
    assert [choice["message"]["content"] for choice in completion["choices"]] == ["a", "b"]


def test_a_tool_call_stream_is_not_collected() -> None:
    tool_call = [{"index": 0, "id": "call_1", "function": {"name": "timetable"}}]

    assert collect([chunk({"tool_calls": tool_call}), chunk({}, "tool_calls")]) is None


def test_a_stream_without_choices_is_not_collected() -> None:
    assert collect([{**chunk({}), "choices": [], "usage": USAGE}]) is None


def test_a_replay_sends_the_text_piece_by_piece_and_keeps_every_space() -> None:
    chunks = list(replay_chunks(COMPLETION, wants_usage=False))

    pieces = [c["choices"][0]["delta"].get("content") for c in chunks]
    assert pieces == ["", "platform  ", "four\n", "now", None]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    assert chunks[-1]["choices"][0]["finish_reason"] == "length"
    assert {c["object"] for c in chunks} == {"chat.completion.chunk"}


def test_a_replay_ends_with_usage_only_when_asked() -> None:
    without = list(replay_chunks(COMPLETION, wants_usage=False))
    with_usage = list(replay_chunks(COMPLETION, wants_usage=True))

    assert len(with_usage) == len(without) + 1
    assert with_usage[-1]["choices"] == []
    assert with_usage[-1]["usage"] == USAGE


def test_collecting_a_replay_gives_back_the_same_completion() -> None:
    collected = collect(list(replay_chunks(COMPLETION, wants_usage=True)))

    assert collected == COMPLETION


async def test_a_replay_is_server_sent_events_that_end_with_done() -> None:
    body = "".join([event async for event in replay(COMPLETION, wants_usage=False)])

    assert parse_events(body)[-1] == DONE
    assert "".join(e["choices"][0]["delta"].get("content") or "" for e in json_events(body)) == (
        "platform  four\nnow"
    )


def test_a_cached_answer_survives_json_and_gets_a_new_id_each_time() -> None:
    answer = CachedAnswer("fake", "sim-large", COMPLETION, 25)

    restored = CachedAnswer.from_json(answer.to_json().encode())
    first, second = restored.fresh_completion(), restored.fresh_completion()

    assert restored == answer
    assert first["choices"] == COMPLETION["choices"]
    assert first["id"].startswith("chatcmpl-")
    assert first["id"] != second["id"] != COMPLETION["id"]
    assert first["created"] >= COMPLETION["created"]
