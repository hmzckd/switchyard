from collections.abc import AsyncIterator

import httpx2
import openai
import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from switchyard.app import create_app
from switchyard.config import Settings
from tests.support.cache import MemoryCache, MemorySemanticStore
from tests.support.catalog import fake_catalog
from tests.support.keys import TEST_KEY, StaticKeys, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.recording import RecordingTransport
from tests.support.usage import MemorySink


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
    return make_settings()


@pytest.fixture
def keys() -> StaticKeys:
    return StaticKeys()


@pytest.fixture
def usage() -> MemorySink:
    return MemorySink()


@pytest.fixture
def limits() -> MemoryLimiter:
    return MemoryLimiter()


@pytest.fixture
def answers() -> MemoryCache:
    return MemoryCache()


@pytest.fixture
def similar() -> MemorySemanticStore:
    return MemorySemanticStore()


@pytest.fixture
def upstream(fake_app: FastAPI) -> RecordingTransport:
    return RecordingTransport(ASGITransport(app=fake_app))


@pytest.fixture
def gateway_app(
    settings: Settings,
    upstream: RecordingTransport,
    keys: StaticKeys,
    usage: MemorySink,
    limits: MemoryLimiter,
    answers: MemoryCache,
    similar: MemorySemanticStore,
) -> FastAPI:
    return create_app(
        settings,
        catalog=fake_catalog(),
        upstream_transport=upstream,
        keys=keys,
        usage_sink=usage,
        limiter=limits,
        cache=answers,
        semantic_store=similar,
    )


@pytest.fixture
async def client(gateway_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with (
        gateway_app.router.lifespan_context(gateway_app),
        AsyncClient(
            transport=ASGITransport(app=gateway_app), base_url="http://gateway", headers=auth()
        ) as client,
    ):
        yield client


@pytest.fixture
async def sdk(gateway_app: FastAPI) -> AsyncIterator[openai.AsyncOpenAI]:
    async with gateway_app.router.lifespan_context(gateway_app):
        http_client = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=gateway_app))
        async with openai.AsyncOpenAI(
            base_url="http://gateway/v1",
            api_key=TEST_KEY,
            http_client=http_client,
            max_retries=0,
        ) as client:
            yield client
