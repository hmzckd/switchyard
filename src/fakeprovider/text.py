import functools
import hashlib
import json
import math
import random
import re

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


WORD = re.compile(r"\w+")


@functools.lru_cache(maxsize=4096)
def word_vector(word: str, dimensions: int) -> tuple[float, ...]:
    rng = random.Random(int.from_bytes(hashlib.sha256(word.encode()).digest()[:8], "big"))
    return tuple(rng.gauss(0.0, 1.0) for _ in range(dimensions))


def embedding(text: str, dimensions: int) -> list[float]:
    words = WORD.findall(text.casefold()) or [text]
    vector = [0.0] * dimensions
    for word in words:
        for index, value in enumerate(word_vector(word, dimensions)):
            vector[index] += value
    length = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / length for value in vector]
