import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Protocol

from switchyard.usage.entries import UsageEntry

logger = logging.getLogger("switchyard.usage")


class RejectedEntries(Exception):
    pass


class UsageSink(Protocol):
    async def __call__(self, entries: Sequence[UsageEntry]) -> None: ...


class UsageRecorder:
    def __init__(
        self,
        sink: UsageSink,
        queue_size: int = 10_000,
        batch_size: int = 100,
        flush_seconds: float = 1.0,
        retry_seconds: float = 1.0,
        shutdown_seconds: float = 10.0,
        observe: Callable[[UsageEntry], None] | None = None,
    ) -> None:
        self.sink = sink
        self.observe = observe
        self.queue: asyncio.Queue[UsageEntry | None] = asyncio.Queue(queue_size)
        self.batch_size = batch_size
        self.flush_seconds = flush_seconds
        self.retry_seconds = retry_seconds
        self.shutdown_seconds = shutdown_seconds
        self.unwritten = 0
        self.stopping = False
        self.task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self.task = asyncio.create_task(self.run(), name="usage-writer")

    async def record(self, entry: UsageEntry) -> None:
        if self.observe is not None:
            self.observe(entry)
        self.unwritten += 1
        await asyncio.shield(self.queue.put(entry))

    async def run(self) -> None:
        while not self.stopping:
            batch = await self.next_batch()
            if batch:
                await self.write(batch)
                self.unwritten -= len(batch)

    async def next_batch(self) -> list[UsageEntry]:
        batch: list[UsageEntry] = []
        loop = asyncio.get_running_loop()
        deadline: float | None = None
        while len(batch) < self.batch_size:
            try:
                async with asyncio.timeout_at(deadline):
                    entry = await self.queue.get()
            except TimeoutError:
                break
            if entry is None:
                self.stopping = True
                break
            batch.append(entry)
            if deadline is None:
                deadline = loop.time() + self.flush_seconds
        return batch

    async def write(self, batch: list[UsageEntry]) -> None:
        delay = self.retry_seconds
        while True:
            try:
                await self.sink(batch)
                return
            except RejectedEntries as error:
                logger.error(
                    "dropped %d usage records the database refused (%s); request ids: %s",
                    len(batch),
                    error,
                    ", ".join(entry.request_id for entry in batch),
                )
                return
            except Exception:
                logger.exception(
                    "could not write %d usage records, retrying in %.1f s", len(batch), delay
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)

    async def close(self) -> None:
        if self.task is None:
            return
        await self.queue.put(None)
        try:
            async with asyncio.timeout(self.shutdown_seconds):
                await self.task
        except TimeoutError:
            logger.error("%d usage records were not written before shutdown", self.unwritten)
        self.task = None
