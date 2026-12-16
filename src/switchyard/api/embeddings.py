from fastapi import APIRouter
from fastapi.responses import JSONResponse

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep, UsageDep
from switchyard.api.limits import LimiterDep, count_request
from switchyard.openai.schemas import EmbeddingRequest
from switchyard.providers.errors import UpstreamError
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
    meter = Meter(usage, route, caller.id, request_id, body.prompt_characters())
    headers = {**route.headers(), **await count_request(limiter, caller, meter)}
    try:
        result = await route.provider.embeddings(route.embedding_body(body), request_id)
    except UpstreamError:
        await meter.finish("error")
        raise
    await meter.finish("ok", result.usage)
    return JSONResponse(result.model_dump(exclude_unset=True), headers=headers)
