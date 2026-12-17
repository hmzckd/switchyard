import json
import re
from collections.abc import AsyncGenerator, Iterator
from typing import Any

from switchyard.openai.sse import DONE, encode_event
from switchyard.providers.base import Chunk

PIECE = re.compile(r"\S+\s*|\s+")


class AnswerCollector:
    def __init__(self) -> None:
        self.head: dict[str, Any] = {}
        self.choices: dict[int, dict[str, Any]] = {}
        self.usage: dict[str, Any] | None = None
        self.unsupported = False

    def add(self, chunk: Chunk) -> None:
        if not self.head:
            self.head = {name: chunk.get(name) for name in ("id", "created", "model")}
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        for choice in chunk.get("choices") or []:
            index = choice.get("index", 0)
            collected = self.choices.setdefault(
                index, {"index": index, "message": {"role": "assistant"}, "finish_reason": None}
            )
            message = collected["message"]
            for name, value in (choice.get("delta") or {}).items():
                if name == "role" or value is None:
                    continue
                if not isinstance(value, str):
                    self.unsupported = True
                    continue
                message[name] = message.get(name, "") + value
            if choice.get("finish_reason"):
                collected["finish_reason"] = choice["finish_reason"]

    def completion(self) -> dict[str, Any] | None:
        if self.unsupported or not self.choices:
            return None
        completion = {
            **self.head,
            "object": "chat.completion",
            "choices": [self.choices[index] for index in sorted(self.choices)],
        }
        if self.usage is not None:
            completion["usage"] = self.usage
        return completion


def replay_chunks(completion: dict[str, Any], wants_usage: bool) -> Iterator[Chunk]:
    head = {
        "id": completion["id"],
        "object": "chat.completion.chunk",
        "created": completion["created"],
        "model": completion["model"],
    }

    def chunk(index: int, delta: dict[str, str], finish_reason: str | None = None) -> Chunk:
        return {
            **head,
            "choices": [{"index": index, "delta": delta, "finish_reason": finish_reason}],
        }

    for choice in completion["choices"]:
        index = choice.get("index", 0)
        yield chunk(index, {"role": "assistant", "content": ""})
        for name, text in (choice.get("message") or {}).items():
            if name == "role" or not isinstance(text, str):
                continue
            for piece in PIECE.findall(text):
                yield chunk(index, {name: piece})
        yield chunk(index, {}, choice.get("finish_reason"))
    if wants_usage and completion.get("usage"):
        yield {**head, "choices": [], "usage": completion["usage"]}


async def replay(completion: dict[str, Any], wants_usage: bool) -> AsyncGenerator[str]:
    for chunk in replay_chunks(completion, wants_usage):
        yield encode_event(json.dumps(chunk, ensure_ascii=False))
    yield encode_event(DONE)
