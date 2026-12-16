from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.openai.schemas import ChatCompletionRequest
from switchyard.providers.errors import UpstreamError
from switchyard.streaming import StreamRelay
from switchyard.usage.meter import Meter

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    caller: CallerDep,
    routes: RouterDep,
    usage: UsageDep,
    request_id: RequestIdDep,
) -> Response:
    route = routes.route(body.model, "chat", caller.allowed_aliases)
    upstream_body = route.chat_body(body)
    headers = route.headers()
    meter = Meter(usage, route, caller.id, request_id, body.prompt_characters())

    if body.stream:
        relay = StreamRelay(
            provider=route.provider.name,
            upstream=route.provider.stream_chat_completion(upstream_body, request_id),
            timeouts=route.timeouts,
            client_wants_usage=body.wants_usage(),
            request_id=request_id,
            alias=route.alias,
            target=route.label,
            on_finish=meter.stream_finished,
        )
        await relay.open()
        return StreamingResponse(
            relay.events(),
            media_type="text/event-stream",
            headers={**headers, "cache-control": "no-cache"},
            background=BackgroundTask(relay.close),
        )

    try:
        completion = await route.provider.chat_completion(upstream_body, request_id)
    except UpstreamError:
        await meter.finish("error")
        raise
    await meter.finish("ok", completion.usage, completion.output_characters())
    return JSONResponse(completion.model_dump(exclude_unset=True), headers=headers)
