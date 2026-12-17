import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import (
    CacheDep,
    MetricsDep,
    RequestIdDep,
    RouterDep,
    SemanticDep,
    UsageDep,
)
from switchyard.api.limits import LimiterDep, Quota
from switchyard.cache.answers import wants_cache
from switchyard.cache.fingerprint import fingerprint
from switchyard.cache.replay import AnswerCollector, replay
from switchyard.cache.slot import CacheSlot, Found
from switchyard.errors import GatewayError
from switchyard.openai.schemas import ChatCompletion, ChatCompletionRequest
from switchyard.providers.errors import UpstreamError
from switchyard.routing.fallback import first_answer
from switchyard.routing.router import Candidate
from switchyard.streaming import StreamOutcome, StreamRelay
from switchyard.usage.cost import estimate_tokens
from switchyard.usage.meter import Meter

router = APIRouter()


async def answer_from_cache(
    found: Found, body: ChatCompletionRequest, meter: Meter, headers: dict[str, str]
) -> Response:
    await meter.served_from_cache(found.answer, found.status)
    headers = {**headers, **found.headers()}
    completion = found.answer.fresh_completion()
    if body.stream:
        return StreamingResponse(
            replay(completion, body.wants_usage()),
            media_type="text/event-stream",
            headers={**headers, "cache-control": "no-cache"},
        )
    return JSONResponse(completion, headers=headers)


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest,
    request: Request,
    caller: CallerDep,
    routes: RouterDep,
    usage: UsageDep,
    limiter: LimiterDep,
    cache: CacheDep,
    similar: SemanticDep,
    metrics: MetricsDep,
    request_id: RequestIdDep,
) -> Response:
    route = routes.route(body.model, "chat", caller.allowed_aliases)
    max_tokens = route.allowed_tokens(body)
    prompt_characters = body.prompt_characters()
    meter = Meter(usage, route, caller.id, request_id, prompt_characters)
    quota = Quota(limiter, caller, request_id, meter)
    await quota.count_request()

    slot: CacheSlot | None = None
    asked = body.upstream_body()
    if wants_cache(request.headers, asked):
        question = similar.question(route, caller.id, asked, max_tokens, request_id)
        slot = CacheSlot(cache, caller.id, fingerprint(route, asked, max_tokens), question)
        meter.cache = "miss"
        if (found := await slot.lookup()) is not None:
            return await answer_from_cache(found, body, meter, quota.headers)

    await quota.hold(estimate_tokens(prompt_characters) + max_tokens, stream=body.stream)
    headers = {**quota.headers, "x-switchyard-cache": meter.cache}
    primary = route.candidates[0]

    if body.stream:
        started = time.monotonic()

        async def open_stream(candidate: Candidate) -> StreamRelay:
            meter.use(candidate)
            collector = AnswerCollector()

            async def stream_finished(outcome: StreamOutcome) -> None:
                if outcome.status == "failed":
                    candidate.breaker.failed()
                else:
                    candidate.breaker.succeeded()
                entry = await meter.stream_finished(outcome)
                await quota.release(entry.tokens)
                completion = collector.completion()
                if (
                    slot is not None
                    and candidate is primary
                    and outcome.status == "completed"
                    and completion is not None
                ):
                    await slot.keep(
                        candidate.provider.name,
                        candidate.target.model,
                        completion,
                        entry.cost_micro_usd,
                    )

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
                on_chunk=None if slot is None else collector.add,
            )
            await relay.open()
            return relay

        try:
            candidate, relay = await first_answer(route, open_stream, request_id)
        except UpstreamError, GatewayError:
            await quota.release((await meter.finish("error")).tokens)
            raise
        return StreamingResponse(
            metrics.relayed(route.alias, relay.events()),
            media_type="text/event-stream",
            headers={**candidate.headers(), **headers, "cache-control": "no-cache"},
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
    document = completion.model_dump(exclude_unset=True)
    if slot is not None and candidate is primary:
        await slot.keep(
            candidate.provider.name, candidate.target.model, document, entry.cost_micro_usd
        )
    return JSONResponse(document, headers={**candidate.headers(), **headers})
