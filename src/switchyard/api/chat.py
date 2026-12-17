import time

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, Quota
from switchyard.errors import GatewayError
from switchyard.openai.schemas import ChatCompletion, ChatCompletionRequest
from switchyard.providers.errors import UpstreamError
from switchyard.routing.fallback import first_answer
from switchyard.routing.router import Candidate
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
    max_tokens = route.allowed_tokens(body)
    prompt_characters = body.prompt_characters()
    meter = Meter(usage, route, caller.id, request_id, prompt_characters)
    quota = Quota(limiter, caller, request_id, meter)
    await quota.admit(estimate_tokens(prompt_characters) + max_tokens, stream=body.stream)

    if body.stream:
        started = time.monotonic()

        async def open_stream(candidate: Candidate) -> StreamRelay:
            meter.use(candidate)

            async def stream_finished(outcome: StreamOutcome) -> None:
                if outcome.status == "failed":
                    candidate.breaker.failed()
                else:
                    candidate.breaker.succeeded()
                entry = await meter.stream_finished(outcome)
                await quota.release(entry.tokens)

            relay = StreamRelay(
                provider=candidate.provider.name,
                upstream=candidate.provider.stream_chat_completion(
                    route.chat_body(body, candidate), request_id
                ),
                timeouts=candidate.timeouts.after(time.monotonic() - started),
                client_wants_usage=body.wants_usage(),
                request_id=request_id,
                alias=route.alias,
                target=candidate.label,
                on_finish=stream_finished,
            )
            await relay.open()
            return relay

        try:
            candidate, relay = await first_answer(route, open_stream, request_id)
        except UpstreamError, GatewayError:
            await quota.release((await meter.finish("error")).tokens)
            raise
        return StreamingResponse(
            relay.events(),
            media_type="text/event-stream",
            headers={**candidate.headers(), **quota.headers, "cache-control": "no-cache"},
            background=BackgroundTask(relay.close),
        )

    async def complete(candidate: Candidate) -> ChatCompletion:
        meter.use(candidate)
        return await candidate.provider.chat_completion(
            route.chat_body(body, candidate), request_id
        )

    try:
        candidate, completion = await first_answer(route, complete, request_id)
    except UpstreamError, GatewayError:
        await quota.release((await meter.finish("error")).tokens)
        raise
    candidate.breaker.succeeded()
    entry = await meter.finish("ok", completion.usage, completion.output_characters())
    await quota.release(entry.tokens)
    return JSONResponse(
        completion.model_dump(exclude_unset=True), headers={**candidate.headers(), **quota.headers}
    )
