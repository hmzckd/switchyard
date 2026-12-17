import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI

from switchyard import __version__
from switchyard.api import admin, chat, embeddings, health, models, usage
from switchyard.api import metrics as metrics_api
from switchyard.api.errors import register_error_handlers
from switchyard.api.request_id import RequestIdMiddleware
from switchyard.cache.answers import AnswerCache
from switchyard.cache.redis_cache import RedisCache
from switchyard.cache.semantic import RouterEmbedder, SemanticCache, SemanticStore
from switchyard.cache.semantic_store import PostgresSemanticStore
from switchyard.config import Settings, environment
from switchyard.db.session import create_engine, session_factory
from switchyard.keys.cache import KeyCache
from switchyard.keys.records import KeyLookup
from switchyard.keys.store import KeyStore
from switchyard.limits.limiter import Limiter
from switchyard.limits.redis_limiter import RedisLimiter, connect
from switchyard.providers.base import Provider
from switchyard.providers.openai_compat import OpenAICompatibleProvider
from switchyard.routing.catalog import Catalog, CatalogError, load_catalog
from switchyard.routing.router import Router
from switchyard.streaming import StreamTimeouts
from switchyard.usage.metrics import Metrics
from switchyard.usage.recorder import UsageRecorder, UsageSink
from switchyard.usage.store import UsageStore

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


def build_router(
    catalog: Catalog,
    settings: Settings,
    client: httpx2.AsyncClient,
    clock: Callable[[], float] = time.monotonic,
) -> Router:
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
    return Router(
        catalog,
        providers,
        default_timeouts(settings),
        breaker_failures=settings.breaker_failures,
        breaker_open_seconds=settings.breaker_open_seconds,
        clock=clock,
    )


def check_semantic_cache(catalog: Catalog, settings: Settings) -> None:
    if not catalog.semantic_aliases():
        return
    name = settings.semantic_cache_embedding_alias
    alias = catalog.aliases.get(name)
    if alias is None or alias.kind != "embedding":
        raise CatalogError(
            f"semantic_cache needs an embedding alias named '{name}' "
            "(SWITCHYARD_SEMANTIC_CACHE_EMBEDDING_ALIAS)"
        )


def build_semantic_cache(
    catalog: Catalog, settings: Settings, router: Router, store: SemanticStore, metrics: Metrics
) -> SemanticCache:
    embedder = RouterEmbedder(
        router, settings.semantic_cache_embedding_alias, settings.semantic_cache_instruction
    )
    return SemanticCache(
        embedder,
        store,
        catalog.semantic_aliases(),
        max_distance=settings.semantic_cache_max_distance,
        timeout_seconds=settings.semantic_cache_timeout_seconds,
        ttl_seconds=settings.cache_ttl_seconds,
        observe_distance=metrics.nearest_distance,
    )


def create_app(
    settings: Settings,
    catalog: Catalog | None = None,
    upstream_transport: httpx2.AsyncBaseTransport | None = None,
    keys: KeyLookup | None = None,
    usage_sink: UsageSink | None = None,
    limiter: Limiter | None = None,
    cache: AnswerCache | None = None,
    semantic_store: SemanticStore | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    models_catalog = catalog or load_catalog(settings.models_file, environment())
    check_semantic_cache(models_catalog, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        sessions = session_factory(engine)
        store = KeyStore(sessions)
        app.state.key_store = store
        app.state.keys = KeyCache(keys or store, settings.key_cache_seconds)
        usage_store = UsageStore(sessions)
        app.state.usage_store = usage_store
        metrics = Metrics()
        app.state.metrics = metrics
        recorder = UsageRecorder(
            usage_sink or usage_store.insert_many,
            queue_size=settings.usage_queue_size,
            batch_size=settings.usage_batch_size,
            flush_seconds=settings.usage_flush_seconds,
            shutdown_seconds=settings.usage_shutdown_seconds,
            observe=metrics.observe,
        )
        app.state.usage = recorder
        redis = connect(settings.redis_url, settings.redis_timeout_seconds)
        app.state.limiter = limiter or RedisLimiter(
            redis,
            lease_seconds=settings.upstream_total_timeout_seconds,
            on_fail_open=metrics.redis_failed,
        )
        app.state.cache = cache or RedisCache(redis, settings.cache_ttl_seconds)
        recorder.start()
        try:
            async with httpx2.AsyncClient(
                transport=upstream_transport,
                timeout=upstream_timeout(settings),
                limits=UPSTREAM_LIMITS,
            ) as client:
                router = build_router(models_catalog, settings, client, clock)
                app.state.router = router
                metrics.watch(router)
                app.state.semantic = build_semantic_cache(
                    models_catalog,
                    settings,
                    router,
                    semantic_store or PostgresSemanticStore(sessions),
                    metrics,
                )
                yield
        finally:
            await recorder.close()
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(title="Switchyard", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(metrics_api.router)
    app.include_router(chat.router)
    app.include_router(embeddings.router)
    app.include_router(models.router)
    app.include_router(admin.router)
    app.include_router(usage.router)
    return app
