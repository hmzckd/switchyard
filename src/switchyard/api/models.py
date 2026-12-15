from fastapi import APIRouter

from switchyard.api.dependencies import RouterDep
from switchyard.openai.schemas import ModelCard, ModelList

router = APIRouter()


@router.get("/v1/models")
async def models(routes: RouterDep) -> ModelList:
    return ModelList(data=[ModelCard(id=name, created=routes.created) for name in routes.aliases()])
