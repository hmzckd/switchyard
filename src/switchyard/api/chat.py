from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.dependencies import ProviderDep, RequestIdDep, SettingsDep
from switchyard.config import Settings
from switchyard.openai.schemas import ChatCompletionRequest
from switchyard.streaming import StreamRelay, StreamTimeouts

router = APIRouter()


def stream_timeouts(settings: Settings) -> StreamTimeouts:
    return StreamTimeouts(
        first_token=settings.upstream_first_token_timeout_seconds,
        idle=settings.upstream_idle_timeout_seconds,
        total=settings.upstream_total_timeout_seconds,
    )


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    provider: ProviderDep,
    settings: SettingsDep,
    request_id: RequestIdDep,
) -> Response:
    headers = {"x-switchyard-provider": provider.name}

    if body.stream:
        relay = StreamRelay(
            provider=provider.name,
            upstream=provider.stream_chat_completion(body.upstream_stream_body(), request_id),
            timeouts=stream_timeouts(settings),
            client_wants_usage=body.wants_usage(),
            request_id=request_id,
        )
        await relay.open()
        return StreamingResponse(
            relay.events(),
            media_type="text/event-stream",
            headers={**headers, "cache-control": "no-cache"},
            background=BackgroundTask(relay.close),
        )

    completion = await provider.chat_completion(body.upstream_body(), request_id)
    return JSONResponse(completion.model_dump(exclude_unset=True), headers=headers)
