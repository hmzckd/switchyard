from fastapi import APIRouter
from fastapi.responses import JSONResponse

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, Quota
from switchyard.errors import GatewayError
from switchyard.openai.schemas import EmbeddingRequest, EmbeddingResponse
from switchyard.providers.errors import UpstreamError
from switchyard.routing.fallback import first_answer
from switchyard.routing.router import Candidate
from switchyard.usage.cost import estimate_tokens
from switchyard.usage.meter import Meter

router = APIRouter()


@router.post("/v1/embeddings")
async def embeddings(
    body: EmbeddingRequest,
    caller: CallerDep,
    routes: RouterDep,
    usage: UsageDep,
    limiter: LimiterDep,
    request_id: RequestIdDep,
) -> JSONResponse:
    route = routes.route(body.model, "embedding", caller.allowed_aliases)
    prompt_characters = body.prompt_characters()
    meter = Meter(usage, route, caller.id, request_id, prompt_characters)
    quota = Quota(limiter, caller, request_id, meter)
    await quota.admit(estimate_tokens(prompt_characters), stream=False)

    async def embed(candidate: Candidate) -> EmbeddingResponse:
        meter.use(candidate)
        return await candidate.provider.embeddings(
            route.embedding_body(body, candidate), request_id
        )

    try:
        candidate, result = await first_answer(route, embed, request_id)
    except UpstreamError, GatewayError:
        await quota.release((await meter.finish("error")).tokens)
        raise
    candidate.breaker.succeeded()
    entry = await meter.finish("ok", result.usage)
    await quota.release(entry.tokens)
    return JSONResponse(
        result.model_dump(exclude_unset=True), headers={**candidate.headers(), **quota.headers}
    )
