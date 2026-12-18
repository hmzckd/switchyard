import asyncio
import json
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from fakeprovider.behavior import Behavior, BehaviorPatch
from fakeprovider.config import FakeSettings
from fakeprovider.schemas import (
    ChatCompletionRequest,
    EmbeddingRequest,
    Usage,
    error_response,
)
from fakeprovider.stats import Stats
from fakeprovider.text import completion_words, count_tokens, embedding, prompt_tokens

HANG_SECONDS = 3600.0


class ProviderError(Exception):
    def __init__(
        self,
        status: int,
        type_: str,
        code: str,
        message: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.type = type_
        self.code = code
        self.message = message
        self.headers = dict(headers or {})


class SimulatedConnectionCut(Exception):
    pass


class ProviderState:
    def __init__(self, settings: FakeSettings) -> None:
        self.settings = settings
        self.reset()

    def reset(self) -> None:
        self.default_behavior = Behavior.from_settings(self.settings)
        self.stats = Stats()
        self.down_until = 0.0

    def is_down(self) -> bool:
        return time.monotonic() < self.down_until


class ChaosRequest(BaseModel):
    seconds: Annotated[float, Field(gt=0)]


class ChaosResponse(BaseModel):
    down_for_seconds: float


async def get_state(request: Request) -> ProviderState:
    state: ProviderState = request.app.state.provider
    return state


StateDep = Annotated[ProviderState, Depends(get_state)]


async def require_api_key(request: Request, state: StateDep) -> None:
    expected = state.settings.api_key
    if expected is None:
        return
    given = request.headers.get("authorization", "")
    if not secrets.compare_digest(given, f"Bearer {expected}"):
        state.stats.rejected_requests += 1
        raise ProviderError(401, "invalid_request_error", "invalid_api_key", "Invalid API key.")


def require_available(state: ProviderState) -> None:
    if state.is_down():
        state.stats.rejected_requests += 1
        raise ProviderError(503, "server_error", "unavailable", "The provider is down.")


def require_model(state: ProviderState, model: str, known: list[str]) -> None:
    if model not in known:
        state.stats.rejected_requests += 1
        raise ProviderError(
            404, "invalid_request_error", "model_not_found", f"The model '{model}' does not exist."
        )


def behavior_for(state: ProviderState, request: Request) -> Behavior:
    try:
        return state.default_behavior.with_headers(request.headers)
    except ValidationError as error:
        state.stats.rejected_requests += 1
        raise ProviderError(
            400, "invalid_request_error", "invalid_request", "Invalid x-fake-* header."
        ) from error


def raise_requested_failure(state: ProviderState, behavior: Behavior) -> None:
    if behavior.fail == "500":
        state.stats.rejected_requests += 1
        raise ProviderError(500, "server_error", "internal_error", "Simulated server error.")
    if behavior.fail == "429":
        state.stats.rejected_requests += 1
        raise ProviderError(
            429,
            "rate_limit_exceeded",
            "rate_limit_exceeded",
            "Simulated rate limit.",
            headers={"retry-after": "1"},
        )


def sse(payload: dict[str, Any] | str) -> str:
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return f"data: {data}\n\n"


class Completion:
    def __init__(self, body: ChatCompletionRequest, behavior: Behavior) -> None:
        wanted = behavior.completion_tokens
        limit = wanted if body.max_tokens is None else min(wanted, body.max_tokens)
        self.id = f"chatcmpl-{uuid.uuid4().hex}"
        self.created = int(time.time())
        self.model = body.model
        self.words = completion_words(body.model, body.messages, limit)
        self.finish_reason = "length" if limit < wanted else "stop"
        prompt = prompt_tokens(body.messages)
        self.usage = Usage(
            prompt_tokens=prompt,
            completion_tokens=len(self.words),
            total_tokens=prompt + len(self.words),
        )

    def text(self) -> str:
        return " ".join(self.words)

    def piece(self, index: int) -> str:
        word = self.words[index]
        return word if index == len(self.words) - 1 else word + " "

    def chunk(
        self, delta: dict[str, str], finish_reason: str | None, include_usage: bool
    ) -> dict[str, Any]:
        chunk: dict[str, Any] = {
            "id": self.id,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }
        if include_usage:
            chunk["usage"] = None
        return chunk

    def usage_chunk(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.model,
            "choices": [],
            "usage": self.usage.model_dump(),
        }

    def response(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "object": "chat.completion",
            "created": self.created,
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": self.text()},
                    "finish_reason": self.finish_reason,
                }
            ],
            "usage": self.usage.model_dump(),
        }


async def stream_completion(
    state: ProviderState, completion: Completion, behavior: Behavior, include_usage: bool
) -> AsyncIterator[str]:
    stats = state.stats
    stats.streams_started += 1
    outcome = "cancelled"
    failing_at = behavior.failing_token(len(completion.words))
    try:
        if behavior.fail == "hang":
            await asyncio.sleep(HANG_SECONDS)
        await asyncio.sleep(behavior.first_token_delay_ms / 1000)
        yield sse(completion.chunk({"role": "assistant", "content": ""}, None, include_usage))
        for index in range(len(completion.words)):
            if index == failing_at and behavior.fail == "stall":
                await asyncio.sleep(HANG_SECONDS)
            if index == failing_at and behavior.fail == "cut":
                outcome = "cut"
                raise SimulatedConnectionCut
            if index > 0:
                await asyncio.sleep(behavior.seconds_per_token())
            stats.tokens_generated += 1
            yield sse(completion.chunk({"content": completion.piece(index)}, None, include_usage))
        yield sse(completion.chunk({}, completion.finish_reason, include_usage))
        if include_usage:
            yield sse(completion.usage_chunk())
        yield sse("[DONE]")
        outcome = "completed"
    finally:
        if outcome == "completed":
            stats.streams_completed += 1
        elif outcome == "cut":
            stats.streams_cut += 1
        else:
            stats.streams_cancelled += 1


async def cut_json_body(document: str) -> AsyncIterator[str]:
    yield document[: len(document) // 2]
    raise SimulatedConnectionCut


router = APIRouter()


@router.post("/v1/chat/completions", dependencies=[Depends(require_api_key)])
async def chat_completions(
    body: ChatCompletionRequest, request: Request, state: StateDep
) -> Response:
    state.stats.chat_requests += 1
    require_available(state)
    require_model(state, body.model, state.settings.models)
    behavior = behavior_for(state, request)
    raise_requested_failure(state, behavior)
    completion = Completion(body, behavior)

    if body.stream:
        include_usage = body.stream_options is not None and body.stream_options.include_usage
        return StreamingResponse(
            stream_completion(state, completion, behavior, include_usage),
            media_type="text/event-stream",
        )

    if behavior.fail in ("hang", "stall"):
        await asyncio.sleep(HANG_SECONDS)
    seconds = behavior.first_token_delay_ms / 1000
    seconds += len(completion.words) * behavior.seconds_per_token()
    await asyncio.sleep(seconds)
    if behavior.fail == "cut":
        state.stats.streams_cut += 1
        return StreamingResponse(
            cut_json_body(json.dumps(completion.response())), media_type="application/json"
        )
    state.stats.tokens_generated += len(completion.words)
    return JSONResponse(completion.response())


@router.post("/v1/embeddings", dependencies=[Depends(require_api_key)])
async def embeddings(body: EmbeddingRequest, state: StateDep) -> dict[str, Any]:
    state.stats.embedding_requests += 1
    require_available(state)
    require_model(state, body.model, state.settings.embedding_models)
    inputs = [body.input] if isinstance(body.input, str) else body.input
    tokens = sum(count_tokens(text) for text in inputs)
    return {
        "object": "list",
        "data": [
            {
                "object": "embedding",
                "index": index,
                "embedding": embedding(text, state.settings.embedding_dimensions),
            }
            for index, text in enumerate(inputs)
        ],
        "model": body.model,
        "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
    }


@router.get("/v1/models", dependencies=[Depends(require_api_key)])
async def models(state: StateDep) -> dict[str, Any]:
    names = state.settings.models + state.settings.embedding_models
    return {
        "object": "list",
        "data": [
            {"id": name, "object": "model", "created": 0, "owned_by": "fakeprovider"}
            for name in names
        ],
    }


@router.get("/_stats")
async def get_stats(state: StateDep) -> Stats:
    return state.stats


@router.put("/_behavior")
async def put_behavior(patch: BehaviorPatch, state: StateDep) -> Behavior:
    state.default_behavior = patch.apply_to(state.default_behavior)
    return state.default_behavior


@router.post("/_chaos")
async def chaos(body: ChaosRequest, state: StateDep) -> ChaosResponse:
    state.down_until = time.monotonic() + body.seconds
    return ChaosResponse(down_for_seconds=body.seconds)


@router.post("/_reset", status_code=204)
async def reset(state: StateDep) -> None:
    state.reset()


async def provider_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ProviderError)
    return JSONResponse(
        error_response(error.message, error.type, error.code),
        status_code=error.status,
        headers=error.headers,
    )


async def validation_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    first = error.errors()[0]
    location = ".".join(str(part) for part in first["loc"][1:])
    message = f"{location}: {first['msg']}" if location else str(first["msg"])
    return JSONResponse(
        error_response(message, "invalid_request_error", "invalid_request"), status_code=400
    )


def create_app(settings: FakeSettings) -> FastAPI:
    app = FastAPI(title="Fake provider")
    app.state.provider = ProviderState(settings)
    app.include_router(router)
    app.add_exception_handler(ProviderError, provider_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    return app
