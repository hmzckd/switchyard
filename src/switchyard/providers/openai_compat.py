import asyncio
import json
from typing import Any

import httpx2
from pydantic import SecretStr, ValidationError

from switchyard.openai.schemas import ChatCompletion
from switchyard.providers.errors import (
    UpstreamProtocolError,
    UpstreamStatusError,
    UpstreamTimeoutError,
    UpstreamUnavailableError,
)


class OpenAICompatibleProvider:
    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: SecretStr | None,
        client: httpx2.AsyncClient,
        total_timeout_seconds: float,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.client = client
        self.total_timeout_seconds = total_timeout_seconds

    def headers(self, request_id: str) -> dict[str, str]:
        headers = {"x-request-id": request_id}
        if self.api_key is not None:
            headers["authorization"] = f"Bearer {self.api_key.get_secret_value()}"
        return headers

    async def chat_completion(self, body: dict[str, Any], request_id: str) -> ChatCompletion:
        url = f"{self.base_url}/chat/completions"
        try:
            async with asyncio.timeout(self.total_timeout_seconds):
                response = await self.client.post(url, json=body, headers=self.headers(request_id))
        except (TimeoutError, httpx2.TimeoutException) as error:
            raise UpstreamTimeoutError(self.name, "no answer in time") from error
        except httpx2.TransportError as error:
            raise UpstreamUnavailableError(self.name, f"cannot connect ({error})") from error

        if response.status_code >= 400:
            raise UpstreamStatusError(self.name, response.status_code, error_message(response))
        try:
            return ChatCompletion.model_validate_json(response.content)
        except ValidationError as error:
            raise UpstreamProtocolError(self.name, "invalid answer") from error


def error_message(response: httpx2.Response) -> str:
    try:
        body = response.json()
    except json.JSONDecodeError:
        return response.text[:200] or response.reason_phrase
    match body:
        case {"error": {"message": str(message)}}:
            return message
        case {"error": str(message)}:
            return message
        case _:
            return response.text[:200]
