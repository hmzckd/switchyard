from collections.abc import Callable
from typing import Any

import anyio.to_thread
import pytest
from httpx2 import AsyncClient

CHAT = {"model": "cloud-sim", "messages": [{"role": "user", "content": "hello"}]}

CLIENT_CALLS = [
    ("GET", "/health", None),
    ("GET", "/metrics", None),
    ("GET", "/v1/models", None),
    ("POST", "/v1/embeddings", {"model": "embed", "input": "a"}),
    ("POST", "/v1/chat/completions", CHAT),
    ("POST", "/v1/chat/completions", {**CHAT, "stream": True}),
]


def our_name(call: Callable[..., Any]) -> str | None:
    target = getattr(call, "func", call)
    module = getattr(target, "__module__", "") or ""
    if not module.startswith("switchyard"):
        return None
    return f"{module}.{target.__qualname__}"


@pytest.fixture
def thread_hops(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    hops: list[str] = []
    run_sync = anyio.to_thread.run_sync

    async def recording(call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if (name := our_name(call)) is not None:
            hops.append(name)
        return await run_sync(call, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", recording)
    return hops


@pytest.mark.parametrize(("method", "path", "body"), CLIENT_CALLS)
async def test_client_requests_never_leave_the_event_loop(
    client: AsyncClient,
    thread_hops: list[str],
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    response = await client.request(method, path, json=body)

    assert response.status_code == 200
    assert thread_hops == []
