from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, Quota
from switchyard.openai.schemas import ChatCompletionRequest
from switchyard.providers.errors import UpstreamError
from switchyard.streaming import StreamOutcome, StreamRelay
from switchyard.usage.cost import estimate_tokens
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
    prompt_characters = body.prompt_characters()
    meter = Meter(usage, route, caller.id, request_id, prompt_characters)
    quota = Quota(limiter, caller, request_id, meter)
    await quota.admit(
        estimate_tokens(prompt_characters) + upstream_body["max_tokens"], stream=body.stream
    )
    headers = {**route.headers(), **quota.headers}

    if body.stream:

        async def stream_finished(outcome: StreamOutcome) -> None:
            entry = await meter.stream_finished(outcome)
            await quota.release(entry.tokens)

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
        await quota.release((await meter.finish("error")).tokens)
        raise
    entry = await meter.finish("ok", completion.usage, completion.output_characters())
    await quota.release(entry.tokens)
    return JSONResponse(completion.model_dump(exclude_unset=True), headers=headers)
