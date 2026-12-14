from fastapi import APIRouter
from fastapi.responses import JSONResponse

from switchyard.api.dependencies import ProviderDep, RequestIdDep
from switchyard.errors import invalid_request
from switchyard.openai.schemas import ChatCompletionRequest

router = APIRouter()


@router.post("/v1/chat/completions")
async def chat_completions(
    body: ChatCompletionRequest, provider: ProviderDep, request_id: RequestIdDep
) -> JSONResponse:
    if body.stream:
        raise invalid_request("Streaming is not supported yet.", "stream")
    completion = await provider.chat_completion(body.upstream_body(), request_id)
    return JSONResponse(
        completion.model_dump(exclude_unset=True),
        headers={"x-switchyard-provider": provider.name},
    )
