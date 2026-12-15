from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI

from switchyard import __version__
from switchyard.api import chat, embeddings, health, models
from switchyard.api.errors import register_error_handlers
from switchyard.api.request_id import RequestIdMiddleware
from switchyard.config import Settings, environment
from switchyard.providers.base import Provider
from switchyard.providers.openai_compat import OpenAICompatibleProvider
from switchyard.routing.catalog import Catalog, load_catalog
from switchyard.routing.router import Router
from switchyard.streaming import StreamTimeouts

UPSTREAM_LIMITS = httpx2.Limits(max_connections=1000, max_keepalive_connections=100)


def upstream_timeout(settings: Settings) -> httpx2.Timeout:
    return httpx2.Timeout(
        settings.upstream_total_timeout_seconds,
        connect=settings.upstream_connect_timeout_seconds,
    )


def default_timeouts(settings: Settings) -> StreamTimeouts:
    return StreamTimeouts(
        first_token=settings.upstream_first_token_timeout_seconds,
        idle=settings.upstream_idle_timeout_seconds,
        total=settings.upstream_total_timeout_seconds,
    )


def build_router(catalog: Catalog, settings: Settings, client: httpx2.AsyncClient) -> Router:
    providers: dict[str, Provider] = {
        name: OpenAICompatibleProvider(
            name=name,
            base_url=str(config.base_url),
            api_key=config.api_key,
            client=client,
            total_timeout_seconds=settings.upstream_total_timeout_seconds,
        )
        for name, config in catalog.providers.items()
    }
    return Router(catalog, providers, default_timeouts(settings))


def create_app(
    settings: Settings,
    catalog: Catalog | None = None,
    upstream_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    models_catalog = catalog or load_catalog(settings.models_file, environment())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx2.AsyncClient(
            transport=upstream_transport,
            timeout=upstream_timeout(settings),
            limits=UPSTREAM_LIMITS,
        ) as client:
            app.state.router = build_router(models_catalog, settings, client)
            yield

    app = FastAPI(title="Switchyard", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(embeddings.router)
    app.include_router(models.router)
    return app
