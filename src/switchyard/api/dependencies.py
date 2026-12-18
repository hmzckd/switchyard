from typing import Annotated

from fastapi import Depends, Request

from switchyard.cache.answers import AnswerCache
from switchyard.cache.semantic import SemanticCache
from switchyard.routing.router import Router
from switchyard.usage.metrics import Metrics
from switchyard.usage.recorder import UsageRecorder


async def get_router(request: Request) -> Router:
    router: Router = request.app.state.router
    return router


async def get_request_id(request: Request) -> str:
    request_id: str = request.state.request_id
    return request_id


async def get_cache(request: Request) -> AnswerCache:
    cache: AnswerCache = request.app.state.cache
    return cache


async def get_semantic(request: Request) -> SemanticCache:
    semantic: SemanticCache = request.app.state.semantic
    return semantic


async def get_usage(request: Request) -> UsageRecorder:
    usage: UsageRecorder = request.app.state.usage
    return usage


async def get_metrics(request: Request) -> Metrics:
    metrics: Metrics = request.app.state.metrics
    return metrics


RouterDep = Annotated[Router, Depends(get_router)]
UsageDep = Annotated[UsageRecorder, Depends(get_usage)]
RequestIdDep = Annotated[str, Depends(get_request_id)]
CacheDep = Annotated[AnswerCache, Depends(get_cache)]
SemanticDep = Annotated[SemanticCache, Depends(get_semantic)]
MetricsDep = Annotated[Metrics, Depends(get_metrics)]
