import hashlib
import json
import math
import random

from fakeprovider.schemas import Message

VOCABULARY = (
    "signal",
    "track",
    "train",
    "route",
    "yard",
    "switch",
    "engine",
    "line",
    "station",
    "platform",
    "timetable",
    "freight",
    "carriage",
    "junction",
    "siding",
    "depot",
)


def count_tokens(text: str) -> int:
    return len(text.split())


def prompt_tokens(messages: list[Message]) -> int:
    return sum(count_tokens(message.text()) for message in messages)


def seed_for(model: str, messages: list[Message]) -> int:
    payload = json.dumps(
        {"model": model, "messages": [message.model_dump() for message in messages]},
        sort_keys=True,
        ensure_ascii=False,
    )
    return int.from_bytes(hashlib.sha256(payload.encode()).digest()[:8], "big")


def completion_words(model: str, messages: list[Message], count: int) -> list[str]:
    rng = random.Random(seed_for(model, messages))
    return [rng.choice(VOCABULARY) for _ in range(count)]


def embedding(text: str, dimensions: int) -> list[float]:
    rng = random.Random(int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big"))
    vector = [rng.gauss(0.0, 1.0) for _ in range(dimensions)]
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]
