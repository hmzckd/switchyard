from typing import Annotated

from fastapi import Depends, Request

from switchyard.providers.base import Provider


def get_provider(request: Request) -> Provider:
    provider: Provider = request.app.state.provider
    return provider


def get_request_id(request: Request) -> str:
    request_id: str = request.state.request_id
    return request_id


ProviderDep = Annotated[Provider, Depends(get_provider)]
RequestIdDep = Annotated[str, Depends(get_request_id)]
