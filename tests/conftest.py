from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from switchyard.app import create_app
from switchyard.config import Settings


@pytest.fixture
def fake_settings() -> FakeSettings:
    return FakeSettings(
        _env_file=None,
        first_token_delay_ms=0,
        tokens_per_second=0,
        completion_tokens=5,
        embedding_dimensions=8,
    )


@pytest.fixture
def fake_app(fake_settings: FakeSettings) -> FastAPI:
    return create_fake_app(fake_settings)


@pytest.fixture
async def fake(fake_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=fake_app), base_url="http://fake") as client:
        yield client


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, upstream_base_url="http://fake/v1")


@pytest.fixture
def gateway_app(settings: Settings, fake_app: FastAPI) -> FastAPI:
    return create_app(settings, upstream_transport=ASGITransport(app=fake_app))


@pytest.fixture
async def client(gateway_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with (
        gateway_app.router.lifespan_context(gateway_app),
        AsyncClient(transport=ASGITransport(app=gateway_app), base_url="http://gateway") as client,
    ):
        yield client
