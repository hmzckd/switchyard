import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = ".env"

LogLevel = Literal["debug", "info", "warning", "error"]


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SWITCHYARD_", env_file=ENV_FILE, extra="ignore")

    database_url: str = "postgresql+psycopg://switchyard:switchyard@127.0.0.1:5450/switchyard"


class Settings(DatabaseSettings):
    host: str = "127.0.0.1"
    port: int = Field(default=8700, ge=1, le=65535)
    log_level: LogLevel = "info"

    admin_key: SecretStr = Field(min_length=16)
    key_cache_seconds: float = Field(default=10.0, ge=0)

    usage_queue_size: int = Field(default=10_000, ge=1)
    usage_batch_size: int = Field(default=100, ge=1)
    usage_flush_seconds: float = Field(default=1.0, gt=0)
    usage_shutdown_seconds: float = Field(default=10.0, gt=0)

    redis_url: str = "redis://127.0.0.1:6390/0"
    redis_timeout_seconds: float = Field(default=0.5, gt=0)
    cache_ttl_seconds: int = Field(default=3600, ge=1)
    semantic_cache_embedding_alias: str = "embed"
    semantic_cache_max_distance: float = Field(default=0.06, gt=0, lt=2)
    semantic_cache_timeout_seconds: float = Field(default=2.0, gt=0)
    semantic_cache_instruction: str = ""

    models_file: Path = Path("config/models.yaml")
    upstream_connect_timeout_seconds: float = Field(default=2.0, gt=0)
    upstream_first_token_timeout_seconds: float = Field(default=30.0, gt=0)
    upstream_idle_timeout_seconds: float = Field(default=15.0, gt=0)
    upstream_total_timeout_seconds: float = Field(default=300.0, gt=0)

    breaker_failures: int = Field(default=5, ge=1)
    breaker_open_seconds: float = Field(default=30.0, gt=0)


def environment(env_file: str = ENV_FILE) -> dict[str, str]:
    from_file = {key: value for key, value in dotenv_values(env_file).items() if value is not None}
    return {**from_file, **os.environ}
