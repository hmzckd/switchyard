import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from switchyard.cache.answers import CacheStatus
from switchyard.usage.cost import estimate_tokens

Status = Literal["ok", "error", "cancelled", "limited"]


@dataclass(frozen=True)
class Tokens:
    prompt: int
    completion: int
    estimated: bool


def count_tokens(
    reported: tuple[int, int] | None,
    prompt_characters: int,
    output_characters: int,
    produced: bool,
) -> Tokens:
    if reported is not None:
        return Tokens(reported[0], reported[1], estimated=False)
    if not produced:
        return Tokens(0, 0, estimated=False)
    return Tokens(
        estimate_tokens(prompt_characters), estimate_tokens(output_characters), estimated=True
    )


@dataclass(frozen=True)
class UsageEntry:
    request_id: str
    key_id: uuid.UUID
    alias: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    tokens_estimated: bool
    cost_micro_usd: int
    reference_cost_micro_usd: int
    ttft_ms: int | None
    duration_ms: int
    status: Status
    fallback_used: bool
    cache: CacheStatus
    saved_micro_usd: int
    created_at: datetime

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens
