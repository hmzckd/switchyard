from collections.abc import AsyncGenerator
from typing import Any, Protocol

from switchyard.openai.schemas import ChatCompletion

Chunk = dict[str, Any]


class Provider(Protocol):
    name: str

    async def chat_completion(self, body: dict[str, Any], request_id: str) -> ChatCompletion: ...

    def stream_chat_completion(
        self, body: dict[str, Any], request_id: str
    ) -> AsyncGenerator[Chunk]: ...
