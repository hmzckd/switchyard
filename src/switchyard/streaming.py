import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Literal

from switchyard.errors import from_upstream
from switchyard.openai.schemas import Usage
from switchyard.openai.sse import DONE, encode_event
from switchyard.providers.base import Chunk
from switchyard.providers.errors import UpstreamError, UpstreamTimeoutError

logger = logging.getLogger("switchyard.stream")


@dataclass(frozen=True)
class StreamTimeouts:
    first_token: float
    idle: float
    total: float

    def after(self, seconds: float) -> StreamTimeouts:
        return replace(self, total=self.total - seconds)


@dataclass
class StreamOutcome:
    status: Literal["completed", "cancelled", "failed"] = "cancelled"
    ttft_seconds: float | None = None
    usage: Usage | None = None
    error_code: str | None = None
    output_characters: int = 0


FinishHook = Callable[[StreamOutcome], Awaitable[None]]
ChunkHook = Callable[[Chunk], None]


def is_visible(chunk: Chunk) -> bool:
    for choice in chunk.get("choices") or []:
        if choice.get("finish_reason"):
            return True
        delta = choice.get("delta") or {}
        if any(value for key, value in delta.items() if key != "role"):
            return True
    return False


def visible_characters(chunk: Chunk) -> int:
    total = 0
    for choice in chunk.get("choices") or []:
        delta = choice.get("delta") or {}
        total += sum(
            len(value) for key, value in delta.items() if key != "role" and isinstance(value, str)
        )
    return total


class StreamRelay:
    def __init__(
        self,
        provider: str,
        upstream: AsyncGenerator[Chunk],
        timeouts: StreamTimeouts,
        client_wants_usage: bool,
        request_id: str,
        alias: str,
        target: str,
        on_finish: FinishHook | None = None,
        on_chunk: ChunkHook | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.upstream = upstream
        self.timeouts = timeouts
        self.client_wants_usage = client_wants_usage
        self.request_id = request_id
        self.alias = alias
        self.target = target
        self.on_finish = on_finish
        self.on_chunk = on_chunk
        self.finished = False
        self.clock = clock
        self.started = clock()
        self.buffered: list[Chunk] = []
        self.outcome = StreamOutcome()

    def elapsed(self) -> float:
        return self.clock() - self.started

    async def next_chunk(self, wait_limit: float) -> Chunk:
        wait = min(wait_limit, self.timeouts.total - self.elapsed())
        try:
            async with asyncio.timeout(max(wait, 0)):
                chunk = await anext(self.upstream)
        except TimeoutError as error:
            raise UpstreamTimeoutError(self.provider, "the stream stopped") from error
        if self.on_chunk is not None:
            self.on_chunk(chunk)
        if chunk.get("usage"):
            self.outcome.usage = Usage.model_validate(chunk["usage"])
        self.outcome.output_characters += visible_characters(chunk)
        return chunk

    async def open(self) -> None:
        try:
            while True:
                chunk = await self.next_chunk(self.timeouts.first_token - self.elapsed())
                self.buffered.append(chunk)
                if is_visible(chunk):
                    self.outcome.ttft_seconds = self.elapsed()
                    return
        except StopAsyncIteration:
            return
        except UpstreamError:
            await self.close()
            raise

    async def events(self) -> AsyncGenerator[str]:
        try:
            for chunk in self.buffered:
                if (event := self.client_event(chunk)) is not None:
                    yield event
            while True:
                try:
                    chunk = await self.next_chunk(self.timeouts.idle)
                except StopAsyncIteration:
                    break
                if (event := self.client_event(chunk)) is not None:
                    yield event
            yield encode_event(DONE)
            self.outcome.status = "completed"
        except UpstreamError as error:
            failure = from_upstream(error)
            self.outcome.status = "failed"
            self.outcome.error_code = failure.code
            yield encode_event(json.dumps(failure.body()))
            yield encode_event(DONE)
        finally:
            await self.close()
            await self.finish()

    async def close(self) -> None:
        await self.upstream.aclose()

    async def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        self.log()
        if self.on_finish is not None:
            await asyncio.shield(self.on_finish(self.outcome))

    def client_event(self, chunk: Chunk) -> str | None:
        if not self.client_wants_usage:
            if not chunk.get("choices") and chunk.get("usage"):
                return None
            chunk = {key: value for key, value in chunk.items() if key != "usage"}
        return encode_event(json.dumps(chunk, ensure_ascii=False))

    def log(self) -> None:
        usage = self.outcome.usage
        ttft = self.outcome.ttft_seconds
        logger.info(
            "stream %s ttft_ms=%s prompt_tokens=%s completion_tokens=%s error=%s "
            "alias=%s target=%s request_id=%s",
            self.outcome.status,
            None if ttft is None else round(ttft * 1000),
            None if usage is None else usage.prompt_tokens,
            None if usage is None else usage.completion_tokens,
            self.outcome.error_code,
            self.alias,
            self.target,
            self.request_id,
        )
