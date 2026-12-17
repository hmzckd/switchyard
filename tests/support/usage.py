import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from switchyard.usage.entries import UsageEntry


def usage_entry(**overrides: Any) -> UsageEntry:
    fields: dict[str, Any] = {
        "request_id": uuid.uuid4().hex,
        "key_id": uuid.uuid7(),
        "alias": "cloud-sim",
        "provider": "fake",
        "model": "sim-large",
        "prompt_tokens": 10,
        "completion_tokens": 20,
        "tokens_estimated": False,
        "cost_micro_usd": 110,
        "reference_cost_micro_usd": 110,
        "ttft_ms": 5,
        "duration_ms": 50,
        "status": "ok",
        "fallback_used": False,
        "cache": "bypass",
        "saved_micro_usd": 0,
        "created_at": datetime.now(UTC),
    }
    return UsageEntry(**{**fields, **overrides})


class MemorySink:
    def __init__(self, failures: int = 0, error: Exception | None = None) -> None:
        self.batches: list[list[UsageEntry]] = []
        self.calls = 0
        self.failures = failures
        self.error = error or ConnectionError("database is down")
        self.gate = asyncio.Event()
        self.gate.set()

    @property
    def entries(self) -> list[UsageEntry]:
        return [entry for batch in self.batches for entry in batch]

    async def __call__(self, entries: Sequence[UsageEntry]) -> None:
        self.calls += 1
        await self.gate.wait()
        if self.failures > 0:
            self.failures -= 1
            raise self.error
        self.batches.append(list(entries))
