from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer

from switchyard.app import create_app
from switchyard.db.session import create_engine, session_factory
from switchyard.keys.store import KeyStore
from tests.support.cache import MemoryCache
from tests.support.catalog import fake_catalog
from tests.support.keys import make_settings
from tests.support.limits import MemoryLimiter
from tests.support.recording import RecordingTransport

ALEMBIC_INI = Path(__file__).parents[2] / "alembic.ini"


def alembic_config(database_url: str) -> Config:
    config = Config(ALEMBIC_INI)
    config.set_main_option("sqlalchemy.url", database_url)
    config.attributes["configure_logging"] = False
    return config


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg18", driver="psycopg") as postgres:
        url = postgres.get_connection_url()
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE semantic_cache, usage_records, api_keys"))
    yield engine
    await engine.dispose()


@pytest.fixture
def store(engine: AsyncEngine) -> KeyStore:
    return KeyStore(session_factory(engine))


@pytest.fixture
def gateway_app(database_url: str, engine: AsyncEngine, upstream: RecordingTransport) -> FastAPI:
    settings = make_settings(database_url=database_url)
    return create_app(
        settings,
        catalog=fake_catalog(),
        upstream_transport=upstream,
        limiter=MemoryLimiter(),
        cache=MemoryCache(),
    )
