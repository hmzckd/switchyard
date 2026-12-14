from typing import Any, Protocol

from switchyard.openai.schemas import ChatCompletion


class Provider(Protocol):
    name: str

    async def chat_completion(self, body: dict[str, Any], request_id: str) -> ChatCompletion: ...
