import asyncio
from collections.abc import Awaitable, Callable


async def eventually(
    check: Callable[[], Awaitable[bool]], within_seconds: float = 2.0, interval: float = 0.02
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within_seconds
    while not await check():
        if loop.time() > deadline:
            raise TimeoutError(f"condition not met within {within_seconds} seconds")
        await asyncio.sleep(interval)
