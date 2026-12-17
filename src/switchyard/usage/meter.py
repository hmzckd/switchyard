import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from switchyard.cache.answers import CachedAnswer, CacheStatus
from switchyard.openai.schemas import EmbeddingUsage, Usage
from switchyard.routing.router import Candidate, Route
from switchyard.streaming import StreamOutcome
from switchyard.usage.cost import cost_micro_usd
from switchyard.usage.entries import Status, UsageEntry, count_tokens
from switchyard.usage.recorder import UsageRecorder

STREAM_STATUS: dict[str, Status] = {"completed": "ok", "failed": "error", "cancelled": "cancelled"}


def reported(usage: Usage | EmbeddingUsage | None) -> tuple[int, int] | None:
    match usage:
        case Usage():
            return usage.prompt_tokens, usage.completion_tokens
        case EmbeddingUsage():
            return usage.prompt_tokens, 0
        case _:
            return None


class Meter:
    def __init__(
        self,
        recorder: UsageRecorder,
        route: Route,
        key_id: uuid.UUID,
        request_id: str,
        prompt_characters: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.recorder = recorder
        self.route = route
        self.candidate = route.candidates[0]
        self.cache: CacheStatus = "bypass"
        self.key_id = key_id
        self.request_id = request_id
        self.prompt_characters = prompt_characters
        self.clock = clock
        self.started = clock()

    def use(self, candidate: Candidate) -> None:
        self.candidate = candidate

    async def finish(
        self,
        status: Status,
        usage: Usage | EmbeddingUsage | None = None,
        output_characters: int = 0,
        ttft_seconds: float | None = None,
    ) -> UsageEntry:
        produced = status == "ok" or ttft_seconds is not None or output_characters > 0
        tokens = count_tokens(reported(usage), self.prompt_characters, output_characters, produced)
        price = self.candidate.price
        return await self.record(
            provider=self.candidate.target.provider,
            model=self.candidate.target.model,
            prompt_tokens=tokens.prompt,
            completion_tokens=tokens.completion,
            tokens_estimated=tokens.estimated,
            cost_micro_usd=cost_micro_usd(price, tokens.prompt, tokens.completion),
            reference_cost_micro_usd=cost_micro_usd(
                price.reference_rate(), tokens.prompt, tokens.completion
            ),
            ttft_ms=None if ttft_seconds is None else round(ttft_seconds * 1000),
            status=status,
            fallback_used=self.candidate is not self.route.candidates[0],
            saved_micro_usd=0,
        )

    async def stream_finished(self, outcome: StreamOutcome) -> UsageEntry:
        return await self.finish(
            STREAM_STATUS[outcome.status],
            outcome.usage,
            outcome.output_characters,
            outcome.ttft_seconds,
        )

    async def served_from_cache(self, answer: CachedAnswer, status: CacheStatus) -> UsageEntry:
        self.cache = status
        return await self.record(
            provider=answer.provider,
            model=answer.model,
            prompt_tokens=0,
            completion_tokens=0,
            tokens_estimated=False,
            cost_micro_usd=0,
            reference_cost_micro_usd=0,
            ttft_ms=None,
            status="ok",
            fallback_used=False,
            saved_micro_usd=answer.cost_micro_usd,
        )

    async def record(
        self,
        *,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        tokens_estimated: bool,
        cost_micro_usd: int,
        reference_cost_micro_usd: int,
        ttft_ms: int | None,
        status: Status,
        fallback_used: bool,
        saved_micro_usd: int,
    ) -> UsageEntry:
        entry = UsageEntry(
            request_id=self.request_id,
            key_id=self.key_id,
            alias=self.route.alias,
            provider=provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            tokens_estimated=tokens_estimated,
            cost_micro_usd=cost_micro_usd,
            reference_cost_micro_usd=reference_cost_micro_usd,
            ttft_ms=ttft_ms,
            duration_ms=round((self.clock() - self.started) * 1000),
            status=status,
            fallback_used=fallback_used,
            cache=self.cache,
            saved_micro_usd=saved_micro_usd,
            created_at=datetime.now(UTC),
        )
        await self.recorder.record(entry)
        return entry
