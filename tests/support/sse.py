import json
from typing import Any

DONE = "[DONE]"


def parse_events(body: str) -> list[str]:
    return [line.removeprefix("data: ") for line in body.splitlines() if line.startswith("data: ")]


def json_events(body: str) -> list[dict[str, Any]]:
    return [json.loads(event) for event in parse_events(body) if event != DONE]


def streamed_text(body: str) -> str:
    return "".join(
        choice["delta"].get("content") or ""
        for event in json_events(body)
        for choice in event.get("choices") or []
    )
