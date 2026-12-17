from alembic import command
from sqlalchemy import create_engine, inspect

from tests.database.conftest import alembic_config


def test_the_migrations_match_the_models(database_url: str) -> None:
    command.check(alembic_config(database_url))


def test_the_migrations_can_be_undone_and_run_again(database_url: str) -> None:
    config = alembic_config(database_url)

    command.downgrade(config, "base")
    assert tables(database_url) == {"alembic_version"}

    command.upgrade(config, "head")
    assert tables(database_url) == {
        "alembic_version",
        "api_keys",
        "usage_records",
        "semantic_cache",
    }


def tables(database_url: str) -> set[str]:
    engine = create_engine(database_url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
