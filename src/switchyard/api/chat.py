from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, count_request, open_stream
from switchyard.openai.schemas import ChatCompletionRequest
from switchyard.providers.errors import UpstreamError
from switchyard.streaming import StreamOutcome, StreamRelay
from switchyard.usage.meter import Meter

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    caller: CallerDep,
    routes: RouterDep,
    usage: UsageDep,
    limiter: LimiterDep,
    request_id: RequestIdDep,
) -> Response:
    route = routes.route(body.model, "chat", caller.allowed_aliases)
    upstream_body = route.chat_body(body)
    meter = Meter(usage, route, caller.id, request_id, body.prompt_characters())
    headers = {**route.headers(), **await count_request(limiter, caller, meter)}

    if body.stream:
        await open_stream(limiter, caller, request_id, meter, headers)

        async def stream_finished(outcome: StreamOutcome) -> None:
            await limiter.close_stream(caller.id, request_id)
            await meter.stream_finished(outcome)

        relay = StreamRelay(
            provider=route.provider.name,
            upstream=route.provider.stream_chat_completion(upstream_body, request_id),
            timeouts=route.timeouts,
            client_wants_usage=body.wants_usage(),
            request_id=request_id,
            alias=route.alias,
            target=route.label,
            on_finish=stream_finished,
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
