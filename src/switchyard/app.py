from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI

from switchyard import __version__
from switchyard.api import chat, health
from switchyard.api.errors import register_error_handlers
from switchyard.api.request_id import RequestIdMiddleware
from switchyard.config import Settings
from switchyard.providers.openai_compat import OpenAICompatibleProvider

UPSTREAM_LIMITS = httpx2.Limits(max_connections=1000, max_keepalive_connections=100)


def upstream_timeout(settings: Settings) -> httpx2.Timeout:
    return httpx2.Timeout(
        settings.upstream_total_timeout_seconds,
        connect=settings.upstream_connect_timeout_seconds,
    )


def create_app(
    settings: Settings, upstream_transport: httpx2.AsyncBaseTransport | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx2.AsyncClient(
            transport=upstream_transport,
            timeout=upstream_timeout(settings),
            limits=UPSTREAM_LIMITS,
        ) as client:
            app.state.provider = OpenAICompatibleProvider(
                name="default",
                base_url=str(settings.upstream_base_url),
                api_key=settings.upstream_api_key,
                client=client,
                total_timeout_seconds=settings.upstream_total_timeout_seconds,
            )
            yield

    app = FastAPI(title="Switchyard", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    return app
