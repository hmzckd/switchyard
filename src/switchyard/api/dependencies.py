from typing import Annotated

from fastapi import Depends, Request

from switchyard.config import Settings
from switchyard.providers.base import Provider


def get_provider(request: Request) -> Provider:
    provider: Provider = request.app.state.provider
    return provider


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_request_id(request: Request) -> str:
    request_id: str = request.state.request_id
    return request_id


ProviderDep = Annotated[Provider, Depends(get_provider)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
RequestIdDep = Annotated[str, Depends(get_request_id)]
