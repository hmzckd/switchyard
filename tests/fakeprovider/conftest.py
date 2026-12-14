from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from fakeprovider.app import create_app
from fakeprovider.config import FakeSettings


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
    return create_app(fake_settings)


@pytest.fixture
async def fake(fake_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=fake_app), base_url="http://fake") as client:
        yield client
