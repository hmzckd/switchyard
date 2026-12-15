from fastapi import APIRouter
from fastapi.responses import JSONResponse

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RequestIdDep, RouterDep
from switchyard.openai.schemas import EmbeddingRequest

router = APIRouter()


@router.post("/v1/embeddings")
async def embeddings(
    body: EmbeddingRequest, caller: CallerDep, routes: RouterDep, request_id: RequestIdDep
) -> JSONResponse:
    route = routes.route(body.model, "embedding", caller.allowed_aliases)
    result = await route.provider.embeddings(route.embedding_body(body), request_id)
    return JSONResponse(result.model_dump(exclude_unset=True), headers=route.headers())
