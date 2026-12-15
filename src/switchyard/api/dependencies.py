from typing import Annotated

from fastapi import Depends, Request

from switchyard.routing.router import Router


def get_router(request: Request) -> Router:
    router: Router = request.app.state.router
    return router


def get_request_id(request: Request) -> str:
    request_id: str = request.state.request_id
    return request_id


RouterDep = Annotated[Router, Depends(get_router)]
RequestIdDep = Annotated[str, Depends(get_request_id)]
