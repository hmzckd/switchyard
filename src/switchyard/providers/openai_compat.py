import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx2
from pydantic import SecretStr, ValidationError

from switchyard.openai.schemas import ChatCompletion, EmbeddingResponse
from switchyard.openai.sse import DONE, sse_data
from switchyard.providers.base import Chunk
from switchyard.providers.errors import (
    UpstreamProtocolError,
    UpstreamStatusError,
    UpstreamStreamError,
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

    def url(self, path: str) -> str:
        return f"{self.base_url}/{path}"

    async def post(self, path: str, body: dict[str, Any], request_id: str) -> httpx2.Response:
        try:
            async with asyncio.timeout(self.total_timeout_seconds):
                response = await self.client.post(
                    self.url(path), json=body, headers=self.headers(request_id)
                )
        except (TimeoutError, httpx2.TimeoutException) as error:
            raise UpstreamTimeoutError(self.name, "no answer in time") from error
        except httpx2.TransportError as error:
            raise UpstreamUnavailableError(self.name, f"cannot connect ({error})") from error

        if response.status_code >= 400:
            raise UpstreamStatusError(self.name, response.status_code, error_message(response))
        return response

    async def chat_completion(self, body: dict[str, Any], request_id: str) -> ChatCompletion:
        response = await self.post("chat/completions", body, request_id)
        try:
            return ChatCompletion.model_validate_json(response.content)
        except ValidationError as error:
            raise UpstreamProtocolError(self.name, "invalid answer") from error

    async def embeddings(self, body: dict[str, Any], request_id: str) -> EmbeddingResponse:
        response = await self.post("embeddings", body, request_id)
        try:
            return EmbeddingResponse.model_validate_json(response.content)
        except ValidationError as error:
            raise UpstreamProtocolError(self.name, "invalid answer") from error

    async def stream_chat_completion(
        self, body: dict[str, Any], request_id: str
    ) -> AsyncGenerator[Chunk]:
        request = self.client.build_request(
            "POST", self.url("chat/completions"), json=body, headers=self.headers(request_id)
        )
        try:
            response = await self.client.send(request, stream=True)
        except httpx2.TimeoutException as error:
            raise UpstreamTimeoutError(self.name, "no answer in time") from error
        except httpx2.TransportError as error:
            raise UpstreamUnavailableError(self.name, f"cannot connect ({error})") from error

        try:
            if response.status_code >= 400:
                await response.aread()
                raise UpstreamStatusError(self.name, response.status_code, error_message(response))
            async for data in sse_data(response.aiter_lines()):
                if data == DONE:
                    return
                yield self.parse_chunk(data)
            raise UpstreamStreamError(self.name, "the stream ended without [DONE]")
        except httpx2.TimeoutException as error:
            raise UpstreamTimeoutError(self.name, "the stream stopped") from error
        except httpx2.TransportError as error:
            raise UpstreamStreamError(self.name, f"the connection broke ({error})") from error
        finally:
            await response.aclose()

    def parse_chunk(self, data: str) -> Chunk:
        try:
            chunk = json.loads(data)
        except json.JSONDecodeError as error:
            raise UpstreamProtocolError(self.name, "invalid stream event") from error
        if not isinstance(chunk, dict):
            raise UpstreamProtocolError(self.name, "invalid stream event")
        match chunk:
            case {"error": {"message": str(message)}} | {"error": str(message)}:
                raise UpstreamStreamError(self.name, message)
        return chunk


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
