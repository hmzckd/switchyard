import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = ".env"

LogLevel = Literal["debug", "info", "warning", "error"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SWITCHYARD_", env_file=ENV_FILE, extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8700, ge=1, le=65535)
    log_level: LogLevel = "info"

    models_file: Path = Path("config/models.yaml")
    upstream_connect_timeout_seconds: float = Field(default=2.0, gt=0)
    upstream_first_token_timeout_seconds: float = Field(default=30.0, gt=0)
    upstream_idle_timeout_seconds: float = Field(default=15.0, gt=0)
    upstream_total_timeout_seconds: float = Field(default=300.0, gt=0)


def environment(env_file: str = ENV_FILE) -> dict[str, str]:
    from_file = {key: value for key, value in dotenv_values(env_file).items() if value is not None}
    return {**from_file, **os.environ}
