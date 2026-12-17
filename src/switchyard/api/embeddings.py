from fastapi import APIRouter
from fastapi.responses import JSONResponse

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, Quota
from switchyard.openai.schemas import EmbeddingRequest
from switchyard.providers.errors import UpstreamError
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
    try:
        result = await route.provider.embeddings(route.embedding_body(body), request_id)
    except UpstreamError:
        await quota.release((await meter.finish("error")).tokens)
        raise
    entry = await meter.finish("ok", result.usage)
    await quota.release(entry.tokens)
    return JSONResponse(
        result.model_dump(exclude_unset=True), headers={**route.headers(), **quota.headers}
    )
