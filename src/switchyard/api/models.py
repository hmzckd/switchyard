from fastapi import APIRouter

from switchyard.api.auth import CallerDep
from switchyard.api.dependencies import RouterDep
from switchyard.openai.schemas import ModelCard, ModelList

router = APIRouter()


@router.get("/v1/models")
async def models(caller: CallerDep, routes: RouterDep) -> ModelList:
    names = routes.aliases(caller.allowed_aliases)
    return ModelList(data=[ModelCard(id=name, created=routes.created) for name in names])
