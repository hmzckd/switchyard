from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep
from switchyard.openai.schemas import ChatCompletionRequest
from switchyard.streaming import StreamRelay

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest, caller: CallerDep, routes: RouterDep, request_id: RequestIdDep
) -> Response:
    route = routes.route(body.model, "chat", caller.allowed_aliases)
    upstream_body = route.chat_body(body)
    headers = route.headers()

    if body.stream:
        relay = StreamRelay(
            provider=route.provider.name,
            upstream=route.provider.stream_chat_completion(upstream_body, request_id),
            timeouts=route.timeouts,
            client_wants_usage=body.wants_usage(),
            request_id=request_id,
            alias=route.alias,
            target=route.label,
        )
        await relay.open()
        return StreamingResponse(
            relay.events(),
            media_type="text/event-stream",
            headers={**headers, "cache-control": "no-cache"},
            background=BackgroundTask(relay.close),
        )

    completion = await route.provider.chat_completion(upstream_body, request_id)
    return JSONResponse(completion.model_dump(exclude_unset=True), headers=headers)
